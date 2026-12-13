#!/usr/bin/env python3
"""
Merge two Calibre library folders into a new, empty target library folder.

Layout assumed for each source library:
    <library>/<Author>/<Book Title> (<calibre_id>)/
        metadata.opf
        cover.jpg
        <ebook files: .epub, .azw3, .pdf, .cbr, ...>

For every book (matched by Author folder name + Book Title, ignoring the
"(calibre_id)" suffix) found in either library:

  - A new sequential calibre_id is assigned, starting at 1 and incrementing
    for every book copied (whether it came from one library or both).
  - The "Library.<name>" subject tag(s) added use the final path component
    of each source library argument (e.g. /tmp/Josh -> "Library.Josh").
  - metadata.opf is produced by running the merge_opf.py logic:
      * book exists in both libraries:
            merge(file1=lib1_opf, file2=lib2_opf, calibre_id=new_id,
                  prefer="file1",
                  extra_subjects=["Library.<lib1name>", "Library.<lib2name>"])
      * book exists only in library 1:
            merge(file1=lib1_opf, file2=NULL_OPF, calibre_id=new_id,
                  extra_subjects=["Library.<lib1name>"])
      * book exists only in library 2:
            merge(file1=NULL_OPF, file2=lib2_opf, calibre_id=new_id,
                  extra_subjects=["Library.<lib2name>"])
  - cover.jpg and every other file (ebook formats) are copied into the new
    book folder. If both libraries have the book and a same-named file
    differs between them, library 1's copy wins and is placed in the
    target; library 2's losing copy is instead saved under the conflicts
    folder, mirroring the target's Author/Book folder structure (an
    Author/Book folder is only created there if a conflict actually
    occurred for that book).

Usage:
    python merge_libraries.py /path/to/library1 /path/to/library2 \\
        /path/to/target /path/to/conflicts
"""

import argparse
import filecmp
import os
import re
import shutil
import sys
import tempfile
import zipfile

BOOKMARKS_NAME = "META-INF/calibre_bookmarks.txt"

# merge_opf.py must be importable (same directory, or on PYTHONPATH)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_opf  # noqa: E402

NULL_OPF_CONTENT = """<?xml version='1.0' encoding='utf-8'?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="uuid_id" version="2.0">
    <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf" />
</package>
"""

BOOK_DIR_RE = re.compile(r"^(?P<title>.*)\s\((?P<id>\d+)\)$")


def scan_library(lib_path):
    """Return {author: {title: book_dir_path}} for a Calibre library folder."""
    books = {}
    for author in sorted(os.listdir(lib_path)):
        author_path = os.path.join(lib_path, author)
        if not os.path.isdir(author_path):
            continue
        for book_dir in sorted(os.listdir(author_path)):
            book_path = os.path.join(author_path, book_dir)
            if not os.path.isdir(book_path):
                continue
            m = BOOK_DIR_RE.match(book_dir)
            title = m.group("title") if m else book_dir
            books.setdefault(author, {})[title] = book_path
    return books


def library_tag(lib_path):
    """Derive the Library.<name> subject tag from a source library path."""
    name = os.path.basename(os.path.normpath(lib_path))
    return f"Library.{name}"


def copy_single_source_files(book_dir, dst_dir):
    """Copy cover + ebook files (everything except metadata.opf) from a book dir."""
    for fname in sorted(os.listdir(book_dir)):
        if fname == "metadata.opf":
            continue
        fpath = os.path.join(book_dir, fname)
        if os.path.isfile(fpath):
            shutil.copy2(fpath, os.path.join(dst_dir, fname))


def has_metadata_opf(book_dir):
    return book_dir is not None and os.path.isfile(os.path.join(book_dir, "metadata.opf"))


def copy_whole_book_dir(book_dir, dst_dir):
    """Copy every file in a book dir (used for invalid/no-opf books sent to conflicts)."""
    os.makedirs(dst_dir, exist_ok=True)
    for fname in sorted(os.listdir(book_dir)):
        fpath = os.path.join(book_dir, fname)
        if os.path.isfile(fpath):
            shutil.copy2(fpath, os.path.join(dst_dir, fname))


def _is_bookmarks_name(name):
    return name == BOOKMARKS_NAME or os.path.basename(name) == os.path.basename(BOOKMARKS_NAME)


def _ignored_name(name):
    return _is_bookmarks_name(name) or name.lower().endswith(".opf")


def _dir_listing(dir_path):
    """Return {relpath (posix-style): size} for every file under dir_path."""
    out = {}
    for root, _dirs, files in os.walk(dir_path):
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, dir_path).replace(os.sep, "/")
            out[rel] = os.path.getsize(full)
    return out


def _zip_listing(zip_path):
    with zipfile.ZipFile(zip_path) as z:
        return {i.filename: i.file_size for i in z.infolist()}


def _compare_listings(infos1, infos2):
    """
    Compare two {name: size} dicts, ignoring any name matching the bookmarks
    file and any name ending in ".opf".

    Returns None if there's a real difference. Otherwise returns
    `bookmarks_side`: 0 if no relevant difference (including possibly
    differing/matching ignored names), 1 if only file 1 has a
    bookmarks-named entry, 2 if only file 2 has one.
    """
    names1 = {n for n in infos1 if not _ignored_name(n)}
    names2 = {n for n in infos2 if not _ignored_name(n)}
    if names1 != names2:
        return None
    if any(infos1[n] != infos2[n] for n in names1):
        return None

    has1 = any(_is_bookmarks_name(n) for n in infos1)
    has2 = any(_is_bookmarks_name(n) for n in infos2)
    if has1 and not has2:
        return 1
    if has2 and not has1:
        return 2
    return 0


def epub_bookmarks_only_diff(p1, p2):
    """
    Compare two epub (zip) files, ignoring META-INF/calibre_bookmarks.txt
    and any file with a ".opf" extension entirely.

    Returns (keeper_path, bookmarks_decided) if otherwise identical, where
    bookmarks_decided is True if exactly one side has the bookmarks file
    (keeper_path is the one WITHOUT it), or False if the only differences
    were ignored names (keeper_path is p1, kept arbitrarily).

    Returns None if there's a real conflict (or either isn't a valid epub).
    """
    if not (p1.lower().endswith(".epub") and p2.lower().endswith(".epub")):
        return None
    try:
        infos1 = _zip_listing(p1)
        infos2 = _zip_listing(p2)
    except zipfile.BadZipFile:
        return None

    side = _compare_listings(infos1, infos2)
    if side is None:
        return None
    if side == 1:
        return (p2, True)
    if side == 2:
        return (p1, True)
    return (p1, False)


def azw3_mobi_only_diff(p1, p2):
    """
    Compare two .azw3 or .mobi files (same extension on both sides) by
    unpacking each with the `mobi` library (https://github.com/iscc/mobi)
    and comparing the resulting files/listing, ignoring the bookmarks file
    and any ".opf" file, same as epub_bookmarks_only_diff.

    Returns (keeper_path, bookmarks_decided), or None if there's a real
    conflict, the files aren't a matching azw3/mobi pair, or the `mobi`
    package isn't available / extraction fails (in which case it's treated
    as a normal conflict).
    """
    ext1 = os.path.splitext(p1)[1].lower()
    ext2 = os.path.splitext(p2)[1].lower()
    if ext1 != ext2 or ext1 not in (".azw3", ".mobi"):
        return None

    try:
        import mobi
    except ImportError:
        print(f"  Note: 'mobi' package not installed; cannot do a "
              f"content-aware comparison of {os.path.basename(p1)!r}, "
              f"treating as a real conflict")
        return None

    def listing_for(path):
        tempdir, filepath = mobi.extract(path)
        try:
            if filepath.lower().endswith((".epub", ".zip")):
                return _zip_listing(filepath)
            return _dir_listing(os.path.dirname(filepath))
        finally:
            shutil.rmtree(tempdir, ignore_errors=True)

    try:
        infos1 = listing_for(p1)
        infos2 = listing_for(p2)
    except Exception as exc:
        print(f"  Note: failed to unpack/compare {os.path.basename(p1)!r} "
              f"with the mobi library ({exc}); treating as a real conflict")
        return None

    side = _compare_listings(infos1, infos2)
    if side is None:
        return None
    if side == 1:
        return (p2, True)
    if side == 2:
        return (p1, True)
    return (p1, False)


def copy_merged_files(src1, src2, dst_dir, conflict_book_dir_factory,
                       compare_azw3_mobi=False):
    """
    Copy cover + ebook files from both source book dirs into dst_dir.

    Files present in only one source are copied as-is. Files present in
    both with identical content are copied once. Files present in both
    with differing content: source 1's version wins and is copied to
    dst_dir; source 2's version is the loser and is copied into the
    conflicts folder (created on first use via conflict_book_dir_factory()).

    If compare_azw3_mobi is True, conflicting .azw3/.mobi files are also
    given the bookmarks/opf-ignoring content comparison (via the `mobi`
    library) before being treated as a real conflict.
    """
    names1 = {f for f in os.listdir(src1)
              if f != "metadata.opf" and os.path.isfile(os.path.join(src1, f))}
    names2 = {f for f in os.listdir(src2)
              if f != "metadata.opf" and os.path.isfile(os.path.join(src2, f))}

    for name in sorted(names1 | names2):
        p1 = os.path.join(src1, name)
        p2 = os.path.join(src2, name)
        in1, in2 = name in names1, name in names2

        if in1 and in2:
            if filecmp.cmp(p1, p2, shallow=False):
                shutil.copy2(p1, os.path.join(dst_dir, name))
                continue

            ext1 = os.path.splitext(p1)[1].lower()
            ext2 = os.path.splitext(p2)[1].lower()

            result = None
            method = None
            if ext1 == ".epub" and ext2 == ".epub":
                result = epub_bookmarks_only_diff(p1, p2)
                method = "epub"
            elif compare_azw3_mobi and ext1 == ext2 and ext1 in (".azw3", ".mobi"):
                result = azw3_mobi_only_diff(p1, p2)
                method = "mobi/azw3"
            if result is not None:
                keeper, bookmarks_decided = result
                discarded = p2 if keeper == p1 else p1
                discarded_src = "library 1" if discarded == p1 else "library 2"
                shutil.copy2(keeper, os.path.join(dst_dir, name))
                if bookmarks_decided:
                    print(f"  {name!r} ({method}): only difference is "
                          f"{BOOKMARKS_NAME!r} (ignoring any .opf files); "
                          f"discarded {discarded_src} version (the one containing it)")
                else:
                    # Identical ignoring META-INF/calibre_bookmarks.txt and
                    # any .opf files -- arbitrarily kept library 1's copy.
                    print(f"  {name!r} ({method}): identical except for .opf "
                          f"file(s) (and/or {BOOKMARKS_NAME!r} present/absent "
                          f"the same way in both); kept library 1 version, "
                          f"discarded library 2 version")
                continue

            # Conflict: library 1 wins, library 2's copy goes to conflicts folder.
            shutil.copy2(p1, os.path.join(dst_dir, name))
            conflict_dir = conflict_book_dir_factory()
            shutil.copy2(p2, os.path.join(conflict_dir, name))
            print(f"  Conflict on {name!r}: kept library 1 version, "
                  f"saved library 2 version to {conflict_dir}")
        elif in1:
            shutil.copy2(p1, os.path.join(dst_dir, name))
        else:
            shutil.copy2(p2, os.path.join(dst_dir, name))


def merge_library(lib1, lib2, target, conflicts, null_opf_path,
                   compare_azw3_mobi=False, tag_map=None, unmapped_tags=None):
    books1 = scan_library(lib1)
    books2 = scan_library(lib2)
    tag1 = library_tag(lib1)
    tag2 = library_tag(lib2)

    authors = sorted(set(books1) | set(books2))
    next_id = 1
    total = 0

    for author in authors:
        titles1 = books1.get(author, {})
        titles2 = books2.get(author, {})
        titles = sorted(set(titles1) | set(titles2))

        for title in titles:
            src1 = titles1.get(title)
            src2 = titles2.get(title)
            has1 = has_metadata_opf(src1)
            has2 = has_metadata_opf(src2)

            # Any source side that's present but missing metadata.opf is
            # invalid for merging and gets dumped into conflicts/ wholesale,
            # using its original (old-id) folder name to avoid collisions.
            def dump_invalid(book_dir, label):
                orig_name = os.path.basename(book_dir)
                dst = os.path.join(conflicts, author, orig_name)
                if os.path.isdir(dst):
                    dst = os.path.join(conflicts, author, f"{orig_name} ({label})")
                copy_whole_book_dir(book_dir, dst)
                print(f"  {author} / {orig_name}: missing metadata.opf in "
                      f"{label}; copied to {dst}, excluded from merge")

            if src1 is not None and not has1:
                dump_invalid(src1, "library 1")
                src1 = None
            if src2 is not None and not has2:
                dump_invalid(src2, "library 2")
                src2 = None

            if src1 is None and src2 is None:
                # Both sides invalid (or the only side(s) present lacked
                # metadata.opf) -- nothing left to merge for this title.
                continue

            new_id = next_id
            next_id += 1
            total += 1

            book_folder_name = f"{title} ({new_id})"
            dest_book_dir = os.path.join(target, author, book_folder_name)
            os.makedirs(dest_book_dir, exist_ok=True)

            # Lazily create the matching Author/Book folder under conflicts/
            # only if a real file conflict is found for this book.
            conflict_book_dir = {"path": None}

            def conflict_book_dir_factory(author=author, book_folder_name=book_folder_name):
                if conflict_book_dir["path"] is None:
                    path = os.path.join(conflicts, author, book_folder_name)
                    os.makedirs(path, exist_ok=True)
                    conflict_book_dir["path"] = path
                return conflict_book_dir["path"]

            if src1 and src2:
                print(f"[{new_id}] {author} / {title}  (both libraries)")
                opf1 = os.path.join(src1, "metadata.opf")
                opf2 = os.path.join(src2, "metadata.opf")
                tree = merge_opf.merge(
                    opf1, opf2, new_id,
                    prefer="file1",
                    extra_subjects=[tag1, tag2],
                    tag_map=tag_map,
                    unmapped_tags=unmapped_tags,
                )
                copy_merged_files(src1, src2, dest_book_dir, conflict_book_dir_factory,
                                   compare_azw3_mobi=compare_azw3_mobi)
            elif src1:
                print(f"[{new_id}] {author} / {title}  (library 1 only)")
                opf1 = os.path.join(src1, "metadata.opf")
                tree = merge_opf.merge(
                    opf1, null_opf_path, new_id,
                    extra_subjects=[tag1],
                    tag_map=tag_map,
                    unmapped_tags=unmapped_tags,
                )
                copy_single_source_files(src1, dest_book_dir)
            else:
                print(f"[{new_id}] {author} / {title}  (library 2 only)")
                opf2 = os.path.join(src2, "metadata.opf")
                tree = merge_opf.merge(
                    null_opf_path, opf2, new_id,
                    extra_subjects=[tag2],
                    tag_map=tag_map,
                    unmapped_tags=unmapped_tags,
                )
                copy_single_source_files(src2, dest_book_dir)

            tree.write(os.path.join(dest_book_dir, "metadata.opf"),
                       encoding="utf-8", xml_declaration=True)

    print(f"\nDone. {total} book(s) written to {target}")


def main():
    ap = argparse.ArgumentParser(description="Merge two Calibre library folders")
    ap.add_argument("library1")
    ap.add_argument("library2")
    ap.add_argument("target")
    ap.add_argument("conflicts",
                     help="Folder to save losing (library 2) copies of conflicting files")
    ap.add_argument("--compare-azw3-mobi", action="store_true",
                     help="For conflicting .azw3/.mobi files, unpack both with the "
                          "'mobi' library (pip install mobi) and treat them as "
                          "duplicates if they differ only in an ignored .opf file "
                          "and/or the calibre bookmarks file, same as epub handling.")
    ap.add_argument("--tag-map",
                     help="CSV file remapping dc:subject values across the merged "
                          "library. Column 1 is the tag as found in the metadata, "
                          "column 2 is its replacement(s), ';'-delimited for "
                          "one-to-many, or empty to remove that tag.")
    ap.add_argument("--unmapped-tags-out",
                     help="If --tag-map is given, write every subject tag found "
                          "across both libraries that is NOT present in the tag "
                          "map to this file (one per line), so they can be added.")
    args = ap.parse_args()

    if not os.path.isdir(args.library1):
        sys.exit(f"Not a directory: {args.library1}")
    if not os.path.isdir(args.library2):
        sys.exit(f"Not a directory: {args.library2}")

    if os.path.exists(args.target):
        if not os.path.isdir(args.target):
            sys.exit(f"Target exists and is not a directory: {args.target}")
        if os.listdir(args.target):
            sys.exit(f"Target directory must be empty: {args.target}")
    else:
        os.makedirs(args.target)

    if os.path.exists(args.conflicts):
        if not os.path.isdir(args.conflicts):
            sys.exit(f"Conflicts path exists and is not a directory: {args.conflicts}")
        if os.listdir(args.conflicts):
            sys.exit(f"Conflicts directory must be empty: {args.conflicts}")
    else:
        os.makedirs(args.conflicts)

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".opf", delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(NULL_OPF_CONTENT)
        null_opf_path = tmp.name

    tag_map = merge_opf.load_tag_map(args.tag_map) if args.tag_map else None
    unmapped_tags = set() if tag_map is not None else None

    try:
        merge_library(
            os.path.abspath(args.library1),
            os.path.abspath(args.library2),
            os.path.abspath(args.target),
            os.path.abspath(args.conflicts),
            null_opf_path,
            compare_azw3_mobi=args.compare_azw3_mobi,
            tag_map=tag_map,
            unmapped_tags=unmapped_tags,
        )
    except ValueError as exc:
        sys.exit(f"Merge error: {exc}")
    finally:
        os.unlink(null_opf_path)

    if unmapped_tags:
        if args.unmapped_tags_out:
            with open(args.unmapped_tags_out, "w", encoding="utf-8") as f:
                for tag in sorted(unmapped_tags, key=str.lower):
                    f.write(tag + "\n")
            print(f"\n{len(unmapped_tags)} tag(s) not found in tag map written "
                  f"to {args.unmapped_tags_out}")
        else:
            print(f"\nNote: {len(unmapped_tags)} tag(s) not found in tag map "
                  f"(use --unmapped-tags-out to save this list):")
            for tag in sorted(unmapped_tags, key=str.lower):
                print(f"  {tag}")


if __name__ == "__main__":
    main()
