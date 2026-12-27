import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet, InvalidToken

from scripts import recovery


def test_backup_pair(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    folder = tmp_path / now.strftime(recovery.FORMAT)
    folder.mkdir()
    (folder / "status.log").write_text("Both restores verified")
    for name in recovery.SOURCES:
        path = folder / (name + ".dump")
        path.write_bytes((name + " private mock data").encode())
        (folder / (name + ".verified.json")).write_text(json.dumps({
            "sha256": recovery.checksum(path), "bytes": path.stat().st_size, "rows": {}}))
    assert recovery.latest(tmp_path, now) == folder
    with pytest.raises(ValueError):
        recovery.latest(tmp_path, now + timedelta(hours=31))
    key = tmp_path / "test.recovery-key"
    key.write_bytes(Fernet.generate_key())
    cipher = Fernet(key.read_bytes())
    drive = tmp_path / "drive"
    with pytest.raises(ValueError):
        recovery.seal(folder, drive, cipher)
    drive.mkdir()
    target = recovery.seal(folder, drive, cipher)
    encrypted = target / "local.dump.fernet"
    data = encrypted.read_bytes()
    assert b"private mock data" not in data
    recovery.seal(folder, drive, cipher)
    assert encrypted.read_bytes() == data
    restored = tmp_path / "restored"
    monkeypatch.setattr("sys.argv", ["recovery", "--recover-from", str(target), "--output",
                                     str(restored), "--key", str(key)])
    recovery.main()
    assert recovery.validate(restored, "local") == {}
    with pytest.raises(FileExistsError):
        recovery.main()
    with pytest.raises(InvalidToken):
        recovery.seal(folder, drive, Fernet(Fernet.generate_key()))
    encrypted.write_bytes(data[:-10])
    with pytest.raises(InvalidToken):
        recovery.seal(folder, drive, cipher)
    (folder / "neon.dump").write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        recovery.latest(tmp_path, now)
    (folder / "status.log").write_text("failed")
    with pytest.raises(ValueError):
        recovery.latest(tmp_path, now)
