"""Export the canonical OpenAPI document (source of generated TypeScript contracts)."""
import json
from pathlib import Path

from kiro_api.main import create_app

out = Path(__file__).resolve().parents[1] / "packages" / "contracts" / "openapi.json"
out.write_text(json.dumps(create_app().openapi(), indent=2, ensure_ascii=False) + "\n")
print(f"wrote {out}")
