from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

WHITELIST_PATH = Path(__file__).resolve().parent / "book_whitelist.json"

STOP_TITLES = {"it", "es", "er", "sie", "ich", "wir", "die", "der", "das", "red", "one", "out", "run", "art"}


def _clean_title(raw: str) -> str:
    cleaned = re.sub(r"\s*\([^)]*\)", "", raw or "")
    cleaned = re.sub(r"\s*[:\-–]\s*.*$", "", cleaned) if len(cleaned) > 35 else cleaned
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def _clean_author(raw: str) -> str:
    cleaned = re.sub(r"\s*\([^)]*\)", "", raw or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def import_goodreads_json(input_path: Path, min_len: int = 4) -> tuple[int, int]:
    if not input_path.is_file():
        raise FileNotFoundError(f"Datei nicht gefunden: {input_path}")

    incoming = json.loads(input_path.read_text(encoding="utf-8"))
    if isinstance(incoming, dict):
        incoming_items = incoming.get("books") or incoming.get("items") or []
    elif isinstance(incoming, list):
        incoming_items = incoming
    else:
        raise ValueError("Erwartet eine JSON-Liste von {title, author} Objekten.")

    if WHITELIST_PATH.is_file():
        wl = json.loads(WHITELIST_PATH.read_text(encoding="utf-8"))
    else:
        wl = {"authors": [], "titles": []}

    authors = set(wl.get("authors") or [])
    titles = set(wl.get("titles") or [])
    before_a, before_t = len(authors), len(titles)

    for entry in incoming_items:
        if not isinstance(entry, dict):
            continue
        t = _clean_title(str(entry.get("title") or ""))
        a = _clean_author(str(entry.get("author") or ""))
        if len(t) >= min_len and t not in STOP_TITLES:
            titles.add(t)
        if len(a) >= min_len:
            authors.add(a)

    wl["authors"] = sorted(authors)
    wl["titles"] = sorted(titles)
    WHITELIST_PATH.write_text(json.dumps(wl, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return len(authors) - before_a, len(titles) - before_t


def main() -> None:
    parser = argparse.ArgumentParser(description="Importiert eine Goodreads-JSON-Liste in app/book_whitelist.json")
    parser.add_argument("json_file", type=Path, help="Pfad zur heruntergeladenen goodreads_books.json")
    args = parser.parse_args()
    added_a, added_t = import_goodreads_json(args.json_file)
    print(f"[OK] Goodreads-Import abgeschlossen: +{added_a} Autoren, +{added_t} Titel in {WHITELIST_PATH.name}.")


if __name__ == "__main__":
    main()
