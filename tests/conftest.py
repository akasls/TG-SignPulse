from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Ensure pytest runs in an isolated temporary APP_DATA_DIR so local dev DB/sessions are never polluted.
if not os.getenv("TG_SIGNPULSE_TEST_USE_REAL_DATA"):
    _TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="tg_signpulse_pytest_"))
    os.environ["APP_DATA_DIR"] = str(_TEST_DATA_DIR)
