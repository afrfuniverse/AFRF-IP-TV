from functools import lru_cache
import json
from pathlib import Path
from fastapi import HTTPException

I18N_DIR = Path(__file__).parent / "i18n"
SUPPORTED_CODES = ("en", "tr", "ru", "fa")
DEFAULT_LANGUAGE = "en"

@lru_cache(maxsize=8)
def get_translation(code: str) -> dict:
    code = (code or DEFAULT_LANGUAGE).lower()
    if code not in SUPPORTED_CODES:
        raise HTTPException(status_code=404, detail="Unsupported language")
    with (I18N_DIR / f"{code}.json").open("r", encoding="utf-8") as f:
        return json.load(f)

def supported_languages() -> list[dict]:
    rows = []
    for code in SUPPORTED_CODES:
        data = get_translation(code)
        meta = data.get("_meta", {})
        rows.append({
            "code": code,
            "name": meta.get("name", code),
            "native_name": meta.get("native_name", code),
            "direction": meta.get("direction", "ltr"),
        })
    return rows
