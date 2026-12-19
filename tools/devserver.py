"""Development server on a separate port and data folder (LECTOR_DATA), so testing never touches the real library."""
import os, sys
from pathlib import Path
os.environ.setdefault("LECTOR_DATA", sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "lector-test-data"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import uvicorn
uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("LECTOR_PORT", 8792)))
