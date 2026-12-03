"""WEB-T11 criterion 9: print the API's OpenAPI schema, for the dashboard's generated types.

Usage, from services/api/: python dump_openapi.py > openapi.json
"""
import json
import sys

from handler import app

json.dump(app.openapi(), sys.stdout, indent=2, sort_keys=True)
sys.stdout.write("\n")
