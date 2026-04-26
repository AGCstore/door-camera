"""Enroll faces into the database.

Three modes:

    # 1. Manual: copy specific photos under a known name.
    python enroll.py --name alice photos/a1.jpg photos/a2.jpg

    # 2. Auto-discover: scan a folder, cluster all faces by similarity,
    #    create known_faces/cluster_<id>/ folders. Rename them afterward.
    python enroll.py --discover ~/Pictures

    # 3. Auto-search: given one labelled reference photo, find every other
    #    photo in a folder containing the same person and enroll them.
    python enroll.py --search photos/me.jpg --in ~/Pictures --name agc

    # Just rebuild encodings.pkl from existing known_faces/ folders.
    python enroll.py --rebuild
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import face_recognition

from door_camera.discover import cluster_directory, find_matching
from door_camera.faces import FaceDatabase

KNOWN_FACES_DIR = Path("known_faces")


def _copy_into(person: str, sources: list[Path]) -> int:
    person_dir = KNOWN_FACES_DIR / person
    person_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    for src in sources:
        if not src.is_file():
            print(f"[skip] {src} is not a file")
            continue
        dst = person_dir / src.name
        if dst.exists():
            # avoid overwriting; suffix with -N
            i = 1
            while True:
                cand = person_dir / f"{src.stem}-{i}{src.suffix}"
                if not cand.exists():
                    dst = cand
                    break
                i += 1
        shutil.copy2(src, dst)
        print(f"[ok] copied {src} -> {dst}")
        n += 1
    return n


def cmd_manual(args) -> int:
    if not args.name or not args.images:
        print("error: --name and at least one image are required")
        return 2
    _copy_into(args.name, args.images)
    return cmd_rebuild(args)


def cmd_discover(args) -> int:
    root = args.discover.expanduser()
    if not root.is_dir():
        print(f"error: {root} is not a directory")
        return 2
    print(f"[..] scanning {root} (this can take a while for large libraries)")
    clusters = cluster_directory(root, tolerance=args.cluster_tolerance)
    KNOWN_FACES_DIR.mkdir(exist_ok=True)
    for cid, members in clusters.items():
        # tiny clusters are usually noise (single false positive); skip if requested
        if len(members) < args.min_cluster_size:
            continue
        out = KNOWN_FACES_DIR / f"cluster_{cid:03d}"
        out.mkdir(exist_ok=True)
        for path, _box, _enc in members:
            dst = out / path.name
            if not dst.exists():
                shutil.copy2(path, dst)
        print(f"[ok] cluster_{cid:03d}: {len(members)} photo(s) -> {out}")
    print()
    print("Next: rename each `cluster_NNN/` folder to the person's name, then re-run:")
    print("    python enroll.py --rebuild")
    return 0


def cmd_search(args) -> int:
    if not args.name or not args.in_dir:
        print("error: --search requires --name and --in <dir>")
        return 2
    ref_img = face_recognition.load_image_file(str(args.search))
    ref_encs = face_recognition.face_encodings(ref_img)
    if not ref_encs:
        print(f"error: no face found in reference {args.search}")
        return 2
    if len(ref_encs) > 1:
        print(f"warning: {args.search} has multiple faces; using the first")
    ref = ref_encs[0]

    root = args.in_dir.expanduser()
    print(f"[..] searching {root} for matches of {args.search.name}")
    matches = find_matching(ref, root, tolerance=args.search_tolerance)
    if not matches:
        print("[!] no matches found")
        return 0
    print(f"[ok] found {len(matches)} matching photo(s)")
    _copy_into(args.name, [m[0] for m in matches])
    # also copy the reference itself
    _copy_into(args.name, [args.search])
    return cmd_rebuild(args)


def cmd_rebuild(_args) -> int:
    db = FaceDatabase(KNOWN_FACES_DIR)
    db.build()
    print(f"[ok] cached {len(db.faces)} face encoding(s) at {db.cache_path}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Enroll faces.")
    p.add_argument("--name", help="Identity for manual or search modes.")
    p.add_argument("images", nargs="*", type=Path, help="(manual mode) image files to enroll.")
    p.add_argument("--discover", type=Path, metavar="DIR",
                   help="Auto-discover and cluster faces under DIR.")
    p.add_argument("--cluster-tolerance", type=float, default=0.5,
                   help="Lower = stricter clustering (default 0.5).")
    p.add_argument("--min-cluster-size", type=int, default=2,
                   help="Skip clusters smaller than this (default 2).")
    p.add_argument("--search", type=Path, metavar="REFERENCE",
                   help="Auto-search: reference photo of the target person.")
    p.add_argument("--in", dest="in_dir", type=Path, metavar="DIR",
                   help="Directory to search in (with --search).")
    p.add_argument("--search-tolerance", type=float, default=0.55,
                   help="Distance threshold for --search (default 0.55).")
    p.add_argument("--rebuild", action="store_true",
                   help="Just rebuild encodings.pkl from known_faces/.")
    args = p.parse_args()

    if args.rebuild:
        return cmd_rebuild(args)
    if args.discover:
        return cmd_discover(args)
    if args.search:
        return cmd_search(args)
    return cmd_manual(args)


if __name__ == "__main__":
    raise SystemExit(main())
