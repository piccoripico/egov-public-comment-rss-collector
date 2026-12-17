# Specification

[日本語](spec.md) | English

## Collection

`sync` retrieves the RSS feeds for public comment notices and published results (`pcm_list.xml`, `pcm_result.xml`). Case URLs are extracted from RSS. No network requests are made outside the RSS feeds.

> This repository does not include software for collecting data from e-Gov Public Comment web pages (case listings and detail pages).

The RSS 1.0 (RDF) structure is validated, including `channel`, `items/Seq` and `item`. The listed URLs must match each item's `about` and `link`, including order and count. Each item must contain exactly one `title`, `link`, `description` and `dc:date` (an empty description is allowed). The channel's `about` must match the feed URL. An empty `Seq` is treated as zero items.

Structurally invalid RSS responses are stored as `rss_rejection` with the original body and failure record, without updating case information. Rejected originals are retained after a successful retrieval of the same feed. The `source` command exports a rejected original as `original.bin`.

Line breaks within valid description field values are preserved. Unlabelled continuation lines belong to the preceding field. Both full-width and half-width colons are recognized for 電話 (telephone), Tel and 代表番号 (main telephone number). Values of repeated labels are retained. Lines preceding the first field label are stored in `raw_lines`.

Detail-page information (notices, published results and past cases) in an existing database can also be queried. Detail-page collection candidates identified through RSS are queued but are not processed by `sync`.

## Storage and queries

SQLite stores original RSS XML and detail-page HTML, parsed information and collection history separately by source. Original documents are deduplicated by SHA-256.

The temporary `cases` view, created when connecting to the database, joins the latest RSS and detail-page information by case ID (`case_id`) and type (`kind`). It includes cases found in only one source. The latest RSS record is selected by descending last observation time, `source_id` and `position`. RSS observation times have microsecond precision. The same ordering rule applies to records with identical timestamps. Detail-page information comes from the current revision.

- For shared fields, detail-page values take precedence. If a field is absent from the detail page, its RSS value is used. Explicitly blank values are preserved.
- Case titles and URLs are unified. RSS telephone numbers and main telephone numbers are combined into the contact field. The promulgation date and the date on which the subject was established are kept distinct; they are mapped only when the detail page contains the latter field but not the former. With RSS alone, the original field label is retained.
- RSS publication timestamps, original documents and source-specific values are available in the collection history. Uncollected fields are omitted or left blank in the output, not inferred.
- Listing (ordered by latest observation), queries, export and integrated CSV use the common view. Document and reference links come from stored detail-page information. Integrated information is not stored redundantly in the database.

## Network access

Only the URLs of the public comment notice and published result RSS feeds are permitted. Redirects are restricted to the same URL. Requests start at least two seconds apart (increase the interval with `--delay N`). Writes to the same database are mutually exclusive.

## CSV

`csv DIRECTORY` outputs `cases.csv` (integrated), `rss.csv` (latest RSS), `pages.csv` (latest detail pages), `documents.csv` and `references.csv` (one link per row). Case information is written as one row per case ID and type. Source-specific CSV files do not fill in values from the other source; the RSS publication timestamp is also exported. Confirmed official field labels are fixed columns; additional fields use their official labels as new columns. Lists are separated by line breaks and missing values are left blank. Encoding is UTF-8 with a BOM. Values are preserved without formula escaping. An existing output destination is not overwritten.

## Verification

`verify` performs read-only checks of database integrity, original document hashes, reparsing results and reference relationships. It recalculates the latest RSS fingerprint records from the original documents and compares them with the stored records. It checks rejected originals for hash, source identity, absence of references and validity of rejection. Verification fails if the latest response for the same feed was rejected; earlier rejections alone do not cause failure after successful retrieval. `--complete` checks evidence of complete listing and detail-page collection; `--complete-archive` additionally checks evidence of document storage. `backup` uses SQLite's backup functionality.

`scripts/reparse_rss.py INPUT OUTPUT` copies the database to a separate file and regenerates only the parsed information from accepted RSS originals, retaining rejected originals. It checks original document hashes and the identity of sources and references, and finalizes the output only if the entire verification passes. The input is not modified.
