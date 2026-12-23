"""Provision the three versioned Argos model packages once per worker host."""
import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

MODELS = Path(__file__).resolve().parents[1] / "reference/models/translation"
PACKAGES = {
    "ar_en": (
        "1_0",
        "bc98cd4e27ca1cebfae9b7086b2ebc635e4dbed45e7cb5f0891cb7d22feacfad",
    ),
    "en_ar": (
        "1_0",
        "e2a6e84337f7ebbb55f9dc61dcba3a861c0d786ae5a46fa198fd8d6473f5c775",
    ),
    "fr_en": (
        "1_9",
        "3b3052fee6bb1e8e8e632a26a723eb2a2c7710dfe73ba61ffd9b83e85d4f14c1",
    ),
}


def install():
    MODELS.mkdir(parents=True, exist_ok=True)
    for pair, (version, digest) in PACKAGES.items():
        folder = MODELS / pair
        stamp = folder / "package.sha256"
        if (
            stamp.exists()
            and stamp.read_text().strip() == digest
            and (folder / "model/model.bin").is_file()
        ):
            continue
        tag = f"translate-{pair}-{version}"
        archive = MODELS / f"{tag}.argosmodel"
        complete = False
        if archive.is_file():
            with archive.open("rb") as f:
                complete = hashlib.file_digest(f, "sha256").hexdigest() == digest
        if not complete:
            subprocess.run(
                [
                    "curl",
                    "--fail",
                    "--location",
                    "--show-error",
                    "--continue-at",
                    "-",
                    "--output",
                    str(archive),
                    f"https://argos-net.com/v1/{tag}.argosmodel",
                ],
                check=True,
            )
        with archive.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError(f"Checksum mismatch for {tag}")
        with tempfile.TemporaryDirectory(dir=MODELS) as temp, ZipFile(archive) as z:
            for member in z.infolist():
                parts = Path(member.filename).parts
                if not parts or ".." in parts or member.is_dir():
                    continue
                relative = Path(*parts[1:])
                if not relative.parts or relative.parts[0] not in (
                    "model",
                    "sentencepiece.model",
                    "metadata.json",
                    "LICENSE",
                    "LICENSE.txt",
                    "README.md",
                ):
                    continue
                output = Path(temp) / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                with z.open(member) as src, output.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
            for required in ("model/model.bin", "sentencepiece.model"):
                if not (Path(temp) / required).is_file():
                    raise ValueError(f"Missing {required} in {tag}")
            folder.mkdir(exist_ok=True)
            shutil.copytree(temp, folder, dirs_exist_ok=True)
        stamp.write_text(digest + "\n")
        archive.unlink()
        print(f"Installed {tag}", flush=True)


if __name__ == "__main__":
    install()
