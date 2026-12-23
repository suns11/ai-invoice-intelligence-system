import os
import random
import tempfile
import uuid
from pathlib import Path

# --- isolated environment: must be set BEFORE the app is imported -------------------------------
_TMP = tempfile.mkdtemp(prefix="docintel_test_")
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_TMP}/test.db", "UPLOAD_DIR": f"{_TMP}/uploads",
    "GEMINI_API_KEY": "", "EXTRACTOR": "rules", "RATE_LIMIT_PER_MIN": "0", "AUTO_START_WORKERS": "false",
    "API_KEY": "", "EMBEDDING_PROVIDER": "local",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services.queue import job_queue  # noqa: E402
from evaluation import synth  # noqa: E402


@pytest.fixture(scope="session")
def client():
    init_db()
    job_queue.start(2)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def tmp(tmp_path) -> Path:
    return tmp_path


@pytest.fixture()
def rng():
    return random.Random(42)


def unique_invoice(rng, template="A", **overrides):
    inv = synth.make_invoice(rng, template, serial=int(uuid.uuid4().int % 10**7))
    inv.update(overrides)
    return inv


@pytest.fixture()
def make_inv(rng):
    return lambda template="A", **kw: unique_invoice(rng, template, **kw)


def upload(client, path: Path, name: str | None = None):
    with open(path, "rb") as f:
        return client.post("/documents/upload", files=[("files", (name or path.name, f.read()))])


def upload_and_wait(client, path: Path, name: str | None = None) -> dict:
    r = upload(client, path, name)
    assert r.status_code == 202, r.text
    doc_id = r.json()["results"][0]["document_id"]
    job_queue.join()
    return client.get(f"/documents/{doc_id}").json()


def _tesseract_ready() -> bool:
    from app.services.ocr import ocr_status

    return ocr_status()["available"]  # same lookup the app uses (PATH, TESSERACT_CMD, Windows folders)


needs_tesseract = pytest.mark.skipif(not _tesseract_ready(), reason="tesseract not installed or language data missing")