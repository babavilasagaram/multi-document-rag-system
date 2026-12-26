"""Install the free Tesseract English model at build time, never during uploads."""
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

REVISION = "87416418657359cb625c412a48b6e1d6d41c29bd"  # pragma: allowlist secret
DIGEST = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"  # pragma: allowlist secret
TARGET = Path(__file__).resolve().parents[2] / ".cache/tessdata/eng.traineddata"


def install():
    if TARGET.exists() and hashlib.sha256(TARGET.read_bytes()).hexdigest() == DIGEST:
        return
    url = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{REVISION}/eng.traineddata"
    with urlopen(url, timeout=60) as response:
        data = response.read(6_000_000)
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Unexpected Tesseract model checksum")
    TARGET.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=TARGET.parent, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).chmod(0o644)
    Path(tmp.name).replace(TARGET)


if __name__ == "__main__":
    install()
