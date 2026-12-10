"""Every file in these tests counts as sent with a message (``runner._sent_item_ids``):
they test what OCR does with a file, not which files it picks. ``test_sent_only.py``
overrides this fixture and tests the pick with the real lookup."""
from __future__ import annotations

import pytest

from agents.memory.ocr_extractor import runner as ocr_runner


@pytest.fixture(autouse=True)
def _every_file_sent(monkeypatch):
    monkeypatch.setattr(ocr_runner, "_sent_item_ids", lambda _sb, ids: {str(i) for i in ids if i})
