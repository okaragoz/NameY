# NameY

A clean little desktop app for tidying up a folder of academic PDFs. Point it at a
directory, let it read the metadata out of every PDF, then batch-rename the files
into a consistent scheme like `Karagoz_2024_Decollement-rheology.pdf`.

![UI Screenshot](src/ui.png)

Built with Python and PySide6 (Qt), so it runs natively on Apple Silicon.

## What it does

- Scans a folder you choose for PDF files (optionally including subfolders).
  Hidden files and macOS clutter (`.DS_Store`, `._` resource files, anything
  inside a dot-folder) are skipped automatically.
- Pulls **Author, Year, Title, Journal** for each paper. It reads the embedded
  XMP and document-info metadata, and can verify the result online.
- **Online lookup via CrossRef and OpenAlex.** Both are free scholarly
  databases with proper public APIs. When a PDF carries a DOI, NameY resolves
  authoritative metadata from it; when it has no DOI but does have a title,
  NameY searches by title to recover the DOI and clean details. You choose
  CrossRef, OpenAlex, both, or off. (Google Scholar is deliberately not used;
  it has no public API and blocks automated access, so it cannot be queried
  reliably or within its terms - OpenAlex covers the same literature.)
- **OCR for scanned PDFs.** Older papers and scans often have no text layer,
  so there is no DOI to read. NameY can render those pages and read the text
  so a DOI (and a rough title) can still be recovered. OCR is built in; use
  the **OCR scanned PDFs** checkbox to switch it on or off per scan.
- Shows everything in an editable table. If a field came out wrong you can fix
  it inline before anything is renamed.
- Lets you design the filename pattern: which fields appear and in what order,
  author style (last name, last name + initials, first author + "et al."),
  title length, capitalisation, and the word separator. A live preview shows
  the result as you tweak it.
- **Keep originals (optional).** Tick this and NameY copies the renamed files
  into a `NameY` subfolder of your chosen folder instead of renaming in place,
  leaving every original untouched.
- Native macOS menu bar (File, Edit, Help) with keyboard shortcuts, and a
  proper app icon.
- Renames safely: you confirm first, name collisions get a numeric suffix, and
  files that fail are reported rather than silently skipped.

## Requirements

- macOS on Apple Silicon (also runs on Intel macOS, Windows, and Linux).
- Python 3.9 or newer.

## Install

```bash
pip install -r requirements.txt
```

This pulls in PySide6, pypdf, and the OCR components (PyMuPDF and
rapidocr-onnxruntime). It is a sizeable download - PySide6 bundles the Qt
framework - so the first install takes a minute or two.

## Run

```bash
python run.py
```

That opens the NameY window. Pick a folder, press **Scan**, review the proposed
names, then press **Rename**.

## Build a standalone NameY.app

If you would rather have a real double-clickable app instead of running it from
a terminal:

```bash
./build_macos.sh
```

This uses PyInstaller to produce `dist/NameY.app`. Drag that into
`/Applications`. The first launch may need a right-click then **Open**, since
the app is not code-signed.

## OCR

NameY reads metadata straight from PDFs that have a text layer. Scanned or very
old PDFs have no text, so there is nothing to read a DOI from - that is what
OCR is for. The OCR engine is installed with NameY, and the **OCR scanned
PDFs** checkbox turns it on or off for a scan.

OCR uses rapidocr-onnxruntime, a self-contained engine that needs no extra
system software (no Tesseract to install). It only runs on files that have no
text layer, so it does not slow down normal PDFs, and recovered values are
flagged in the Source column as `OCR` so you know to double-check them.

## Notes

- **Online lookup needs internet.** Without a connection, set Online lookup to
  Off; NameY still works using only the metadata embedded in each PDF, which
  can be sparser or less accurate.
- Supplying your email is optional. CrossRef and OpenAlex use it to put you in
  their faster "polite" pool; it is not sent anywhere else.
- Title search can occasionally match the wrong paper, so NameY only accepts a
  result whose title closely matches; still, glance over rows it filled in.
- Nothing is renamed until you confirm. In normal mode files are only ever
  moved within their own folder; with Keep originals the originals are left
  completely untouched.

## Project layout

| File                 | Purpose                                            |
|----------------------|----------------------------------------------------|
| `run.py`             | Launcher. Checks dependencies, starts the app.     |
| `app.py`             | The PySide6 user interface.                        |
| `metadata.py`        | Reads metadata embedded in a PDF (no network).     |
| `crossref.py`        | CrossRef lookup - by DOI or by title.              |
| `openalex.py`        | OpenAlex lookup - by DOI or by title.              |
| `ocr.py`             | OCR for scanned / text-less PDFs.                  |
| `renamer.py`         | Filename templating and safe renaming/copying.     |
| `icon.png`           | The app icon.                                      |
| `build_macos.sh`     | Builds a standalone `NameY.app`.                   |
| `requirements.txt`   | Python dependencies.                               |

Version: v0.0.1