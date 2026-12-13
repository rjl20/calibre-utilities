#!/usr/bin/env python3
"""
Merge two Calibre metadata.opf files (same book, two libraries) into one.

Rules applied:
  - dc:description   -> treated like any other conflicting key: if both
        files have one and they differ, ERROR by default, or the --prefer
        file's version wins if --prefer is given.
  - dc:identifier opf:scheme="calibre" -> dropped from both files, then a
        single new one is added with id="calibre_id" and the integer value
        given via the required --calibre-id command line argument.
  - dc:identifier opf:scheme="uuid"    -> collapsed to a single one.
        --uuid-mode random   (default) -> pick one of the two existing uuids at random
        --uuid-mode generate           -> generate a brand new uuid4
  - dc:subject        -> union of both files, kept, de-duplicated (case-insensitive).
  - <meta name="calibre:user_metadata:...">  -> removed entirely.
  - <meta name="calibre:rating">             -> removed entirely.
  - Any other element/key present in only one file -> kept as-is (union).
  - Any other element/key present in BOTH files with the SAME value -> kept once.
  - Any other element/key present in BOTH files with DIFFERENT values ->
        ERROR by default (the whole merge aborts and every conflicting key
        is reported so they can be resolved by hand), UNLESS --prefer is
        given, in which case the chosen file's value wins for every
        conflicting key and no error is raised.

"Key" for conflict-matching purposes:
  - dc:identifier (non calibre/uuid)   -> matched by opf:scheme   (e.g. ISBN, AMAZON)
  - meta (non user_metadata/rating)    -> matched by name         (e.g. calibre:series)
  - any other dc:* element             -> matched by (tag name, sorted attributes)
                                           (e.g. dc:creator matched by file-as/role,
                                           so co-authors don't collide with each other)

Usage:
    python merge_opf.py file1.opf file2.opf -o merged.opf --calibre-id 42
                                                           [--uuid-mode random|generate]
                                                           [--prefer file1|file2]
"""

import argparse
import csv
import random
import sys
import uuid as uuidlib
import xml.etree.ElementTree as ET

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
NS = {"opf": OPF_NS, "dc": DC_NS}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)


def q(tag, ns="dc"):
    return f"{{{NS[ns]}}}{tag}"


def local_name(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def load(path):
    tree = ET.parse(path)
    return tree, tree.getroot()


def find_metadata(root):
    md = root.find("opf:metadata", NS)
    if md is None:
        md = root.find("metadata")
    if md is None:
        raise ValueError(f"Could not find <metadata> element")
    return md


def text_len(elem):
    return len((elem.text or "").strip())


def scheme_of(elem):
    return elem.get(q("scheme", "opf"))


def classify(elem):
    """Return a classification tag for an element.

    One of: 'description', 'subject', 'skip', 'uuid', or
    ('other', key) where key is used to match the same logical
    field across the two files.
    """
    local = local_name(elem.tag)

    if local == "subject":
        return ("subject",)

    if local == "identifier":
        scheme = scheme_of(elem)
        if scheme == "calibre":
            return ("skip",)
        if scheme == "uuid":
            return ("uuid",)
        return ("other", ("identifier", scheme))

    if local == "meta":
        name = elem.get("name") or ""
        if name.startswith("calibre:user_metadata:"):
            return ("skip",)
        if name == "calibre:rating":
            return ("skip",)
        return ("other", ("meta", name))

    attrs = tuple(sorted(elem.attrib.items()))
    return ("other", (local, attrs))


def value_of(elem):
    local = local_name(elem.tag)
    if local == "meta":
        return elem.get("content")
    return (elem.text or "").strip()


def load_tag_map(path):
    """
    Load a tag-remap CSV: column 1 = tag as found in metadata, column 2 =
    replacement(s), semicolon-delimited (one tag can map to several), or
    empty to drop that tag entirely.

    Returns {original_tag_lower: [replacement_tag, ...]} (empty list means
    "remove this tag").
    """
    tag_map = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if not row or not row[0].strip():
                continue
            original = row[0].strip()
            replacement_field = row[1] if len(row) > 1 else ""
            replacements = [t.strip() for t in replacement_field.split(";") if t.strip()]
            tag_map[original.lower()] = replacements
    return tag_map


def merge(file1, file2, calibre_id, uuid_mode="random", prefer=None,
          extra_subjects=None, tag_map=None, unmapped_tags=None):
    tree1, root1 = load(file1)
    _, root2 = load(file2)

    md1 = find_metadata(root1)
    md2 = find_metadata(root2)

    children1 = list(md1)
    children2 = list(md2)

    # --- Calibre identifier: single new one from the command line ---
    calibre_elem = ET.Element(q("identifier"))
    calibre_elem.set(q("scheme", "opf"), "calibre")
    calibre_elem.set("id", "calibre_id")
    calibre_elem.text = str(calibre_id)

    # --- UUID identifier: collapse to one ---
    uuid_candidates = []
    for e in children1 + children2:
        if classify(e)[0] == "uuid":
            uuid_candidates.append(e)

    uuid_elem = ET.Element(q("identifier"))
    uuid_elem.set(q("scheme", "opf"), "uuid")
    uuid_elem.set("id", "uuid_id")
    if uuid_mode == "generate" or not uuid_candidates:
        uuid_elem.text = str(uuidlib.uuid4())
    else:
        uuid_elem.text = (random.choice(uuid_candidates).text or "").strip()

    # --- Subjects: union, de-duplicated case-insensitively, order preserved ---
    tag_map = tag_map or {}
    subjects = []
    seen_subjects = set()

    def add_subject_text(text):
        text = text.strip()
        key = text.lower()
        if text and key not in seen_subjects:
            seen_subjects.add(key)
            new_subj = ET.Element(q("subject"))
            new_subj.text = text
            subjects.append(new_subj)

    for e in children1 + children2:
        if classify(e)[0] == "subject":
            original_text = (e.text or "").strip()
            if not original_text:
                continue
            lookup = original_text.lower()
            if tag_map is not None and lookup not in tag_map and unmapped_tags is not None:
                unmapped_tags.add(original_text)
            if lookup in tag_map:
                for replacement in tag_map[lookup]:
                    add_subject_text(replacement)
                # empty replacement list means the tag is dropped entirely
            else:
                if lookup not in seen_subjects:
                    seen_subjects.add(lookup)
                    subjects.append(e)

    for text in (extra_subjects or []):
        add_subject_text(text)

    # --- Everything else: match by key, union if one-sided, error if conflicting ---
    other1 = {}
    for e in children1:
        kind, *rest = classify(e)
        if kind == "other":
            other1.setdefault(rest[0], e)

    other2 = {}
    for e in children2:
        kind, *rest = classify(e)
        if kind == "other":
            other2.setdefault(rest[0], e)

    conflicts = []
    merged_other = []
    handled_keys = set()

    for e in children1:
        kind, *rest = classify(e)
        if kind != "other":
            continue
        key = rest[0]
        if key in handled_keys:
            continue
        handled_keys.add(key)
        if key in other2:
            v1, v2 = value_of(e), value_of(other2[key])
            if v1 != v2:
                if prefer == "file1":
                    merged_other.append(e)
                elif prefer == "file2":
                    merged_other.append(other2[key])
                else:
                    conflicts.append((key, v1, v2))
            else:
                merged_other.append(e)
        else:
            merged_other.append(e)

    for e in children2:
        kind, *rest = classify(e)
        if kind != "other":
            continue
        key = rest[0]
        if key in handled_keys:
            continue
        handled_keys.add(key)
        merged_other.append(e)  # only present in file2

    if conflicts:
        lines = [f"Merge aborted: {len(conflicts)} conflicting value(s) found:"]
        for key, v1, v2 in conflicts:
            lines.append(f"  - {key!r}:\n      file1: {v1!r}\n      file2: {v2!r}")
        raise ValueError("\n".join(lines))

    # --- Rebuild metadata element ---
    for e in children1:
        md1.remove(e)

    md1.append(calibre_elem)
    md1.append(uuid_elem)
    for e in merged_other:
        md1.append(e)
    for e in subjects:
        md1.append(e)

    return tree1


def main():
    ap = argparse.ArgumentParser(description="Merge two Calibre metadata.opf files")
    ap.add_argument("file1")
    ap.add_argument("file2")
    ap.add_argument("-o", "--output", default="merged.opf")
    ap.add_argument("--calibre-id", type=int, required=True,
                     help="Integer value for the new dc:identifier opf:scheme=\"calibre\"")
    ap.add_argument("--uuid-mode", choices=["random", "generate"], default="random")
    ap.add_argument("--prefer", choices=["file1", "file2"], default=None,
                     help="On conflicting values, use this file's value instead of erroring")
    ap.add_argument("--add-subject", action="append", default=[],
                     help="Add an extra dc:subject. May be given multiple times, "
                          "and/or as a single ';'-separated list, e.g. "
                          "--add-subject \"Tag1;Tag2;Tag3\" or "
                          "--add-subject Tag1 --add-subject Tag2")
    ap.add_argument("--tag-map",
                     help="CSV file remapping dc:subject values. Column 1 is the "
                          "tag as found in the metadata, column 2 is its "
                          "replacement(s), ';'-delimited for one-to-many, or "
                          "empty to remove that tag.")
    ap.add_argument("--unmapped-tags-out",
                     help="If --tag-map is given, write any subject tags found "
                          "in the metadata that are NOT present in the tag map "
                          "to this file (one per line), so they can be added.")
    args = ap.parse_args()

    extra_subjects = []
    for raw in args.add_subject:
        extra_subjects.extend(part for part in raw.split(";") if part.strip())

    tag_map = load_tag_map(args.tag_map) if args.tag_map else None
    unmapped_tags = set() if tag_map is not None else None

    try:
        tree = merge(args.file1, args.file2, args.calibre_id,
                     uuid_mode=args.uuid_mode, prefer=args.prefer,
                     extra_subjects=extra_subjects, tag_map=tag_map,
                     unmapped_tags=unmapped_tags)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)

    tree.write(args.output, encoding="utf-8", xml_declaration=True)
    print(f"Merged OPF written to {args.output}")

    if unmapped_tags:
        if args.unmapped_tags_out:
            with open(args.unmapped_tags_out, "w", encoding="utf-8") as f:
                for tag in sorted(unmapped_tags, key=str.lower):
                    f.write(tag + "\n")
            print(f"{len(unmapped_tags)} tag(s) not found in tag map written "
                  f"to {args.unmapped_tags_out}")
        else:
            print(f"Note: {len(unmapped_tags)} tag(s) not found in tag map: "
                  + ", ".join(sorted(unmapped_tags, key=str.lower)), file=sys.stderr)


if __name__ == "__main__":
    main()
