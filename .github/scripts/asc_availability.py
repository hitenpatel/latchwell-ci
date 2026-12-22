"""Compare the selected storefronts with App Store Connect, without modifying them."""
import re
from urllib.parse import quote, unquote, urlsplit


def territories(call, record_id):
    path = f"/v2/appAvailabilities/{quote(record_id, safe='')}/territoryAvailabilities"
    page = path + "?include=territory&limit=200"
    visited = set()
    settings = {}
    while page:
        if page in visited:
            raise ValueError("Repeated territory availability page")
        visited.add(page)
        result = call("GET", page)
        if not result or not isinstance(result.get("data"), list) or not result["data"]:
            raise ValueError("Missing territory availability data")
        for row in result["data"]:
            try:
                territory = row["relationships"]["territory"]["data"]["id"]
                available = row["attributes"]["available"]
            except (KeyError, TypeError) as exc:
                raise ValueError("Incomplete territory availability") from exc
            if not isinstance(territory, str) or not re.fullmatch("[A-Z]{3}", territory) or not isinstance(available, bool):
                raise ValueError("Invalid territory availability")
            if territory in settings:
                raise ValueError(f"Duplicate territory {territory}")
            settings[territory] = available
        page = (result.get("links") or {}).get("next")
        if page:
            link = urlsplit(page)
            if link.scheme != "https" or link.netloc != "api.appstoreconnect.apple.com" or unquote(link.path) != unquote(path):
                raise ValueError("Unexpected territory availability pagination URL")
            page = path + "?" + link.query
    return settings


def report_availability(call, app_id, expected, emit=print):
    record = call("GET", f"/v1/apps/{app_id}/appAvailabilityV2", missing_ok=True)
    if record is None:
        emit("::warning::No app availability record found")
        return None
    data = record.get("data")
    if not isinstance(data, dict) or not data.get("id") or not isinstance(data.get("attributes"), dict):
        raise ValueError("Incomplete app availability record")
    settings = territories(call, data["id"])
    live = {code for code, available in settings.items() if available}
    emit("availability live: " + (",".join(sorted(live)) or "none"))
    emit("availability in new territories: " + str(data["attributes"].get("availableInNewTerritories")))
    if expected is None:
        emit("::warning::No availability list in metadata to compare")
        return record
    if not isinstance(expected, list) or not all(isinstance(t, str) and re.fullmatch("[A-Z]{3}", t) for t in expected):
        raise ValueError("Invalid metadata availability list")
    wanted = set(expected)
    emit("availability requested: " + ", ".join(f"{t}={settings.get(t, 'absent')}" for t in sorted(wanted)))
    if wanted != live:
        missing = ",".join(sorted(wanted - live)) or "none"
        extra = ",".join(sorted(live - wanted)) or "none"
        emit(f"::warning::App availability differs from metadata. missing: {missing}, unexpected: {extra}")
    else:
        emit("availability matches metadata")
    return record
