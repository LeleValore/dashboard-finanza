"""I moduli leggono DATA_DIR all'import: i test usano una cartella temporanea vuota,
così non toccano mai lo storico vero."""

import os
import sys
import tempfile
from pathlib import Path

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="tutor-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
