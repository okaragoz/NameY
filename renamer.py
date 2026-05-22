"""Filename templating and safe file renaming for NameY."""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

# Subfolder name used when the user chooses to keep the originals.
OUTPUT_SUBDIR = "NameY"

_INVALID = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
MAX_STEM = 150  # keep well under the macOS 255-character limit

# UI label -> internal value. Used both by the combo boxes and the engine.
AUTHOR_STYLES = {
    "First author": "first",
    "First author et al.": "etal",
    "All authors": "all",
}
TITLE_LENGTHS = {
    "Short (6 words)": 6,
    "Medium (12 words)": 12,
    "Long (20 words)": 20,
    "Full title": 0,
}
CASES = {
    "Keep original": "keep",
    "Title Case": "title",
    "lowercase": "lower",
}
SEPARATORS = {
    "Hyphen  -": "-",
    "Underscore  _": "_",
    "Space": " ",
}


@dataclass
class TemplateOptions:
    pattern: str = "{author}_{year}_{title}"
    author_style: str = "first"
    title_max_words: int = 12
    case: str = "keep"
    word_sep: str = "-"


class _SafeDict(dict):
    """format_map helper: unknown {tokens} become empty instead of crashing."""

    def __missing__(self, key):
        return ""


def sanitize(text) -> str:
    """Strip characters that are illegal or awkward in file names."""
    if not text:
        return ""
    text = _INVALID.sub("", str(text))
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .")


def _lastname(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return ""
    if "," in name:
        return name.split(",")[0].strip()
    parts = name.split()
    return parts[-1] if parts else name


def _author_token(authors, style: str, sep: str) -> str:
    names = [n for n in (_lastname(a) for a in (authors or [])) if n]
    if not names:
        return ""
    if style == "all":
        return sep.join(names)
    if style == "etal":
        return names[0] + (" et al" if len(names) > 1 else "")
    return names[0]


def _title_token(title: str, max_words: int) -> str:
    title = sanitize(title)
    if not title:
        return ""
    if max_words and max_words > 0:
        words = title.split()
        if len(words) > max_words:
            title = " ".join(words[:max_words])
    return title


def render_filename(meta, opts: TemplateOptions, fallback_stem: str = "") -> str:
    """Build a '.pdf' file name from metadata and the chosen template."""
    fields = {
        "author": _author_token(meta.authors, opts.author_style, opts.word_sep),
        "year": sanitize(meta.year),
        "title": _title_token(meta.title, opts.title_max_words),
        "journal": sanitize(meta.journal),
        "doi": sanitize(meta.doi),
    }

    if opts.case == "title":
        fields["title"] = fields["title"].title()
        fields["journal"] = fields["journal"].title()
    elif opts.case == "lower":
        for key in ("author", "title", "journal"):
            fields[key] = fields[key].lower()

    sep = opts.word_sep or "-"
    for key, value in list(fields.items()):
        if value:
            fields[key] = re.sub(r"\s+", sep, value.strip())

    pattern = opts.pattern or "{author}_{year}_{title}"
    stem = sanitize(pattern.format_map(_SafeDict(fields)))
    # Collapse separator runs left behind by empty fields, then trim edges.
    stem = re.sub(r"[-_ ]{2,}", lambda m: m.group(0)[0], stem).strip("-_ ")

    if not stem:
        stem = sanitize(fallback_stem) or "untitled"
    if len(stem) > MAX_STEM:
        stem = stem[:MAX_STEM].rstrip("-_ ")
    return stem + ".pdf"


def _is_hidden(path: Path, root: Path) -> bool:
    """True if the file itself, or any folder between it and `root`, is hidden.

    Catches dotfiles, macOS AppleDouble files (._name.pdf) and anything inside
    a hidden directory such as .Trash or .Spotlight-V100.
    """
    if path.name.startswith(".") or path.name.startswith("._"):
        return True
    try:
        relative = path.relative_to(root)
    except ValueError:
        relative = path
    # Check every parent component except the final file name.
    for part in relative.parts[:-1]:
        if part.startswith("."):
            return True
    return False


def find_pdfs(folder, recursive: bool = False):
    """Return a sorted list of visible PDF paths in `folder`.

    Hidden files and files inside hidden folders (anything starting with a
    dot, including macOS ._ resource files) are skipped, and so is NameY's
    own output subfolder.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return []
    entries = folder.rglob("*") if recursive else folder.glob("*")
    pdfs = []
    for p in entries:
        if not p.is_file() or p.suffix.lower() != ".pdf":
            continue
        if _is_hidden(p, folder):
            continue
        if OUTPUT_SUBDIR in p.relative_to(folder).parts[:-1]:
            continue  # don't re-scan files we already produced
        pdfs.append(p)
    return sorted(pdfs, key=lambda p: str(p).lower())


def resolve_unique(target, taken: set):
    """Return a path that collides with neither existing files nor `taken`."""
    target = Path(target)
    if str(target).lower() not in taken and not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    index = 2
    while True:
        candidate = target.with_name(f"{stem} ({index}){suffix}")
        if str(candidate).lower() not in taken and not candidate.exists():
            return candidate
        index += 1


def rename_file(src, dst) -> None:
    """Move/rename a file in place."""
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        return
    src.rename(dst)


def copy_file(src, dst) -> None:
    """Copy a file to `dst`, leaving the original untouched.

    Used by the "keep originals" mode. Metadata (timestamps) is preserved and
    the destination folder is created if needed.
    """
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
