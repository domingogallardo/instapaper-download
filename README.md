# instapaper-download

Small standalone extractor for Instapaper articles.

It contains only the Instapaper-related functionality split out from `docflow`:

- Log in to Instapaper with `INSTAPAPER_USERNAME` and `INSTAPAPER_PASSWORD`.
- Download article HTML from Instapaper reader pages.
- Keep a local download registry so already downloaded article IDs are skipped.
- Clean saved HTML by ensuring UTF-8 metadata, capping oversized image widths, and adding simple reader CSS.
- Convert downloaded Instapaper HTML files to same-stem Markdown files.

It intentionally does not include AI summaries, AI title generation, post-download renaming, intranet generation, local publishing, or document moving.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Credentials

```bash
export INSTAPAPER_USERNAME="you@example.com"
export INSTAPAPER_PASSWORD="your-password"
```

## Usage

Download and process articles into `./articles`:

```bash
instapaper-download all --output-dir ./articles
```

Download only:

```bash
instapaper-download download --output-dir ./articles
```

Clean and convert existing downloaded HTML only:

```bash
instapaper-download process --output-dir ./articles
```

The generated Markdown sits next to the HTML with the same filename stem.

## Tests

```bash
pytest -q
```
