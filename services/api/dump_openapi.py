"""WEB-T11 criterion 9: print the API's OpenAPI schema, for the dashboard's generated types.

Usage, from services/api/: python dump_openapi.py > openapi.json
"""
import json
import sys
from pathlib import Path

# The API imports the shared packages in libs/, as pytest and the image do.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "libs"))

from handler import app  # noqa: E402

json.dump(app.openapi(), sys.stdout, indent=2, sort_keys=True)
sys.stdout.write("\n")
