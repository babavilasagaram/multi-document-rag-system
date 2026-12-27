"""Freshness watchdog and optional encrypted copies of verified backup pairs."""
import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

import psycopg
from cryptography.fernet import Fernet

from scripts.backup import DEST, checksum, fingerprint, restore

FORMAT = "%Y%m%dT%H%M%S%fZ"
SOURCES = ("local", "neon")
MAX_BYTES = 64 * 1024**2  # Fernet authenticates each complete dump in memory.


def latest(root, now):
    folders = sorted(p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{8}T\d{12}Z", p.name))
    if not folders:
        raise ValueError("No snapshots")
    folder = folders[-1]
    started = datetime.strptime(folder.name, FORMAT).replace(tzinfo=timezone.utc)
    if not timedelta() <= now - started <= timedelta(hours=30):
        raise ValueError("Stale backup or invalid clock")
    if (folder / "status.log").read_text().strip() != "Both restores verified":
        raise ValueError("Incomplete backup")
    for name in SOURCES:
        validate(folder, name)
    return folder


def validate(folder, name):
    path = folder / (name + ".dump")
    manifest = json.loads((folder / (name + ".verified.json")).read_bytes())
    if path.stat().st_size != manifest["bytes"] or checksum(path) != manifest["sha256"]:
        raise ValueError("Backup integrity check failed")
    return manifest["rows"]


def seal(source, drive, cipher):
    # Require a pre-existing destination. Never silently create a missing mount.
    if not drive.is_dir():
        raise ValueError("Backup destination unavailable")
    target = drive / source.name
    if not target.exists():
        target.mkdir(mode=0o700)
    for name in SOURCES:
        validate(source, name)
        for ext in (".dump", ".verified.json"):
            original = source / (name + ext)
            if original.stat().st_size > MAX_BYTES:
                raise ValueError("File exceeds encrypted export limit")
            output = target / (original.name + ".fernet")
            data = original.read_bytes()
            if not output.exists():
                with output.open("xb") as stream:
                    stream.write(cipher.encrypt(data))
                    stream.flush()
                    os.fsync(stream.fileno())
            if cipher.decrypt(output.read_bytes()) != data:
                raise ValueError("Encrypted copy mismatch")
    return target


def unpack(target, folder, cipher):
    for name in SOURCES:
        for ext in (".dump", ".verified.json"):
            dest = folder / (name + ext)
            data = cipher.decrypt((target / (dest.name + ".fernet")).read_bytes())
            with dest.open("xb") as stream:
                stream.write(data)
        validate(folder, name)


def rehearse(target, cipher):
    with tempfile.TemporaryDirectory(dir=DEST) as tmp:
        folder = Path(tmp)
        unpack(target, folder, cipher)
        for name in SOURCES:
            with restore(folder / (name + ".dump")) as params, psycopg.connect(**params) as db:
                if fingerprint(db) != validate(folder, name):
                    raise ValueError("Restored data mismatch")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--drive", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--rehearse", action="store_true")
    parser.add_argument("--recover-from", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--generate-key", type=Path)
    args = parser.parse_args()
    if args.generate_key:
        with open(args.generate_key, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
            stream.write(Fernet.generate_key())
        return
    if args.recover_from or args.output:
        if not (args.recover_from and args.output and args.key) or args.drive or args.rehearse:
            parser.error("Use --recover-from with --output and --key only")
        cipher = Fernet(args.key.read_bytes())
        args.output.mkdir(mode=0o700, exist_ok=False)
        with tempfile.TemporaryDirectory(dir=args.output) as tmp:
            staging = Path(tmp)
            unpack(args.recover_from, staging, cipher)
            for item in staging.iterdir():
                item.rename(args.output / item.name)
        print("Recovered both dumps. Verify isolated restores before use.")
        return
    if bool(args.drive) != bool(args.key) or (args.rehearse and not args.drive):
        parser.error("Use --drive and --key together for export and rehearsal")
    folder = latest(DEST, datetime.now(timezone.utc))
    if args.drive:
        if (args.key.resolve().is_relative_to(args.drive.resolve())
                or (os.name == "nt" and args.key.resolve().drive.lower() == args.drive.resolve().drive.lower())):
            raise ValueError("Keep the key separate from the copy")
        cipher = Fernet(args.key.read_bytes())
        target = seal(folder, args.drive, cipher)
        if args.rehearse:
            rehearse(target, cipher)
    print("Backup checks passed", folder.name)


if __name__ == "__main__":
    main()
