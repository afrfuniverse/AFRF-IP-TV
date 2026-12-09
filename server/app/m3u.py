import hashlib
import json
import re
from dataclasses import dataclass, field

ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')

@dataclass
class M3UEntry:
    name: str
    stream_url: str
    tvg_id: str | None = None
    tvg_name: str | None = None
    logo: str | None = None
    group_title: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def external_key(self) -> str:
        if self.tvg_id:
            return "tvg:" + self.tvg_id[:120]
        stable = f"{self.name.strip().lower()}|{(self.group_title or '').strip().lower()}"
        return "hash:" + hashlib.sha256(stable.encode()).hexdigest()[:56]

def _normalise_header_name(name: str) -> str | None:
    key = name.strip().lower()
    mapping = {
        "user-agent": "User-Agent",
        "http-user-agent": "User-Agent",
        "referer": "Referer",
        "referrer": "Referer",
        "http-referrer": "Referer",
        "http-referer": "Referer",
        "origin": "Origin",
        "http-origin": "Origin",
    }
    return mapping.get(key)

def parse_m3u(text: str) -> list[M3UEntry]:
    entries: list[M3UEntry] = []
    pending: dict | None = None
    pending_headers: dict[str, str] = {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue

        if line.startswith("#EXTINF:"):
            attrs = dict(ATTR_RE.findall(line))
            name = line.rsplit(",", 1)[-1].strip() if "," in line else attrs.get("tvg-name", "Unnamed")
            pending_headers = {}

            for attr_name in ("user-agent", "http-user-agent", "referer", "referrer", "http-referrer", "origin", "http-origin"):
                value = attrs.get(attr_name)
                header_name = _normalise_header_name(attr_name)
                if value and header_name:
                    pending_headers[header_name] = value.strip()

            pending = {
                "name": name or attrs.get("tvg-name", "Unnamed"),
                "tvg_id": attrs.get("tvg-id"),
                "tvg_name": attrs.get("tvg-name"),
                "logo": attrs.get("tvg-logo"),
                "group_title": attrs.get("group-title"),
            }
            continue

        if pending and line.startswith("#EXTVLCOPT:"):
            payload = line[len("#EXTVLCOPT:"):]
            if "=" in payload:
                key, value = payload.split("=", 1)
                header_name = _normalise_header_name(key)
                if header_name and value.strip():
                    pending_headers[header_name] = value.strip()
            continue

        if pending and line.startswith("#EXTHTTP:"):
            payload = line[len("#EXTHTTP:"):].strip()
            try:
                obj = json.loads(payload)
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        header_name = _normalise_header_name(str(key))
                        if header_name and value:
                            pending_headers[header_name] = str(value).strip()
            except Exception:
                pass
            continue

        if line.startswith("#"):
            continue

        if pending and line.startswith(("http://", "https://")):
            entries.append(M3UEntry(stream_url=line, headers=dict(pending_headers), **pending))
            pending = None
            pending_headers = {}

    return entries
