"""Value parsing shared by the two independently observed car adapters."""
import re
from ..parsing import clean, number


def year(value):
    match = re.search(r"\b(19\d{2}|20\d{2})\b", value or "")
    return int(match[1]) if match else None


def mileage(value):
    return int(number(value)) if value and re.search(r"\d[\d\s]*\s*km\b", value) else None


def price_fields(raw):
    raw = clean(raw)
    return {"price": number(raw), "currency": "EUR" if raw and "€" in raw else None, "price_raw": raw}


def make_model(title):
    for make in ("Land Rover", "Alfa Romeo", "Aston Martin", "DS Automobiles", "Rolls-Royce"):
        if title.startswith(make + " "):
            return make, title[len(make) + 1:]
    pieces = title.split(" ", 1)
    return pieces[0], pieces[1] if len(pieces) > 1 else None


def parameter_values(values):
    fuel = next((v for v in values if re.match(r"Dyzelinas|Benzinas|Elektra|Dujos|Bioetanolis|Vandenilis|Etanolis", v)), None)
    transmission = next((v for v in values if v in {"Automatinė", "Mechaninė"}), None)
    engine = next((v for v in values if re.search(r"\bkW\b|\bl\.|\bL\b|cm³", v)), None)
    odometer = next((v for v in values if re.search(r"\bkm\b", v)), None)
    return {"fuel": fuel, "transmission": transmission, "engine": engine, "mileage_km": mileage(odometer),
            **engine_fields(engine)}


def engine_fields(value):
    value = value or ""
    cc = re.search(r"([0-9][0-9\s]*)\s*(?:cm³|cm3)(?!\w)", value, re.I)
    liters = re.search(r"\b(\d(?:[.,]\d+)?)\s*[lL](?:\.|\b)", value)
    kw = re.search(r"\b(\d+)\s*kW\b", value, re.I)
    ps = re.search(r"\b(\d+)\s*(?:AG|KM|PS)\b", value)
    return {
        "engine_displacement_cc": int("".join(cc[1].split())) if cc else round(float(liters[1].replace(",", ".")) * 1000) if liters else None,
        "engine_power_kw": float(kw[1]) if kw else round(float(ps[1]) * 0.73549875, 2) if ps else None,
        "engine_power_hp": round(float(ps[1]) * 0.98632, 2) if ps else None,
    }


def vin_fields(value):
    if not value:
        return {"vin_status": "unknown"}
    value = value.strip().upper()
    if re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", value):
        return {"vin": value, "vin_status": "available"}
    masked = re.match(r"^([A-Z0-9]{3,16}(?:\.{2,}|…|\*+))", value)
    if masked:
        return {"vin_masked": masked[1], "vin_status": "masked"}
    if any(token in value for token in ("RODYTI", "PARĀDĪT", "WYŚWIETL")):
        return {"vin_status": "not_disclosed"}
    return {"vin_status": "invalid_format"}
