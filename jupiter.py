"""Drikkevandsanalyser fra GEUS Jupiter (https://data.geus.dk/gw-jupiter).

Jupiter er den fællesoffentlige database, som laboratorierne indberetter til.
API'et er et åbent PostgREST-endpoint. Viewet ``www_pltchemwater`` har én række
pr. analyseret stof pr. prøve for et vandværk (anlæg).

Værdier vises først, når kommunen har godkendt prøven. Nye prøver ligger derfor
ofte i Jupiter uden værdi i nogle uger eller måneder. Modulet bruger altid den
seneste prøve MED værdi for hvert stof og rapporterer, hvor mange prøver der
afventer godkendelse.
"""

from __future__ import annotations

import os
import re
import unicodedata
from datetime import date, timedelta

import requests

API = "https://data.geus.dk/gw-jupiter"
TIMEOUT = 90

# Kvalitetskrav ved forbrugers taphane, drikkevandsbekendtgørelsen
# (BEK nr. 1272 af 31/10/2025, bilag 1). "max" er kravet i Jupiters enhed.
# "warn" er grænsen for gul (default WARN_FRACTION af max). "absent" betyder
# "ikke målelig": alt over detektionsgrænsen er en overskridelse.
# compoundno: (objekt-id, navn, ikon, grænser)
STANDARD: dict[int, tuple[str, str, str, dict]] = {
    246: ("nitrat", "Nitrat", "mdi:water-check", {"max": 50}),
    243: ("nitrit", "Nitrit", "mdi:water-check", {"max": 0.1}),
    240: ("ammonium", "Ammonium", "mdi:water-check", {"max": 0.05}),
    312: ("jern", "Jern", "mdi:water-check", {"max": 0.2}),
    322: ("mangan", "Mangan", "mdi:water-check", {"max": 0.05}),
    280: ("calcium", "Calcium", "mdi:water-check", {"max": 200}),
    321: ("magnesium", "Magnesium", "mdi:water-check", {"max": 50}),
    70: ("haardhed", "Hårdhed", "mdi:water-opacity", {}),
    13: ("ph", "pH", "mdi:ph", {"min": 7.0, "max": 8.5, "warn_margin": 0.2}),
    5: ("konduktivitet", "Ledningsevne", "mdi:flash", {"max": 250}),
    15: ("turbiditet", "Turbiditet", "mdi:blur", {"max": 1}),
    25: ("farvetal", "Farvetal", "mdi:palette", {"max": 15}),
    50: ("ilt", "Ilt", "mdi:water-check", {}),
    # Temperatur er et mål ("bør tilstræbes højst 12 °C"), ikke et krav: kun gul.
    1154: ("temperatur", "Vandtemperatur", "mdi:thermometer-water", {"target_max": 12}),
    324: ("natrium", "Natrium", "mdi:shaker", {"max": 175}),
    297: ("chlorid", "Chlorid", "mdi:water-check", {"max": 250}),
    335: ("sulfat", "Sulfat", "mdi:water-check", {"max": 250}),
    308: ("fluorid", "Fluorid", "mdi:tooth", {"max": 1.5}),
    75: ("nvoc", "NVOC", "mdi:leaf", {"max": 4}),
    1686: ("kimtal_22", "Kimtal 22 °C", "mdi:bacteria", {"max": 200}),
    1687: ("kimtal_37", "Kimtal 37 °C", "mdi:bacteria", {}),
    1229: ("e_coli", "E. coli", "mdi:bacteria", {"absent": True}),
    1194: ("coliforme", "Coliforme bakterier", "mdi:bacteria", {"absent": True}),
    1218: ("enterokokker", "Enterokokker", "mdi:bacteria", {"absent": True}),
    2460: ("pfas_4", "PFAS sum af 4", "mdi:molecule", {"max": 0.002}),
    2463: ("pfas_22", "PFAS sum af 22", "mdi:molecule", {"max": 0.1}),
    2251: ("tfa", "TFA", "mdi:molecule", {}),
    270: ("arsen", "Arsen", "mdi:skull-crossbones", {"max": 5}),
    274: ("bly", "Bly", "mdi:pipe", {"max": 5}),
    318: ("kobber", "Kobber", "mdi:pipe", {"max": 2000}),
    326: ("nikkel", "Nikkel", "mdi:pipe", {"max": 20}),
    353: ("zink", "Zink", "mdi:pipe", {}),
    275: ("bor", "Bor", "mdi:water-check", {}),
    351: ("uran", "Uran", "mdi:radioactive", {}),
}
WARN_FRACTION = 0.75  # gul fra 75 % af kvalitetskravet
PESTICIDE_LIMIT = 0.1  # µg/l pr. enkeltstof
PESTICIDE_SUM_LIMIT = 0.5

UNITS = {
    "mg/l": "mg/L",
    "µg/l": "µg/L",
    "ug/l": "µg/L",
    "grader dh": "°dH",
    "grader c": "°C",
    "antal/ml": "CFU/mL",
    "antal/100 ml": "CFU/100 mL",
    "mg pt/l": "mg Pt/L",
    "ms/m": "mS/m",
    "ftu": "FTU",
    "ph": None,
}

STATUS_OK = "ok"
STATUS_WARN = "advarsel"
STATUS_HIGH = "overskredet"
STATUS_NONE = "ingen_graense"


def _flag(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes")


def config_from_env() -> dict | None:
    plant = os.environ.get("JUPITER_PLANT_ID", "").strip()
    if not plant:
        return None
    if not plant.isdigit():
        raise ValueError("JUPITER_PLANT_ID skal være et tal (Jupiters anlægs-ID)")
    return {
        "plant_id": int(plant),
        "plant_name": os.environ.get("JUPITER_PLANT_NAME", "").strip(),
        "years": int(os.environ.get("JUPITER_YEARS", "3")),
        "publish_all": _flag("JUPITER_PUBLISH_ALL", True),
        "include_raw": _flag("JUPITER_INCLUDE_RAW", False),
        "lt_as_zero": _flag("JUPITER_LT_AS_ZERO", True),
        "topic_prefix": os.environ.get("JUPITER_TOPIC_PREFIX", "waterquality/jupiter").strip("/"),
        "discovery_prefix": os.environ.get("MQTT_DISCOVERY_PREFIX", "homeassistant").strip("/"),
    }


def _get(path: str, params: dict) -> list:
    response = requests.get(
        f"{API}/{path}",
        params=params,
        headers={"Accept": "application/json", "User-Agent": "waterquality"},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        raise ValueError(f"Uventet svar fra Jupiter: {str(data)[:200]}")
    return data


def fetch(cfg: dict, today: date | None = None) -> tuple[list, dict]:
    since = (today or date.today()) - timedelta(days=365 * cfg["years"])
    params = {
        "plantid": f"eq.{cfg['plant_id']}",
        "sampledate": f"gte.{since.isoformat()}",
        "select": "sampleid,compoundno,compound,compoundgroup,attribute,amount,unit,sampledate,purpose",
        "order": "sampledate.desc",
    }
    if not cfg["include_raw"]:
        params["purpose"] = "not.ilike.Boring*"
    rows = _get("www_pltchemwater", params)
    plants = _get("drwplant", {"plantid": f"eq.{cfg['plant_id']}", "select": "plantid,plantname,plantaddress"})
    plant = plants[0] if plants else {"plantid": cfg["plant_id"], "plantname": f"Anlæg {cfg['plant_id']}"}
    return rows, plant


def slug(text: str) -> str:
    text = text.lower().replace("æ", "ae").replace("ø", "oe").replace("å", "aa")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")[:60]


def number(value):
    return int(value) if float(value).is_integer() else value


def status(amount: float, below_detection: bool, limits: dict) -> str:
    if limits.get("absent"):
        return STATUS_OK if below_detection or amount == 0 else STATUS_HIGH
    if "target_max" in limits:
        return STATUS_WARN if amount > limits["target_max"] else STATUS_OK
    high, low = limits.get("max"), limits.get("min")
    if high is None and low is None:
        return STATUS_NONE
    if below_detection:
        return STATUS_OK
    if (high is not None and amount > high) or (low is not None and amount < low):
        return STATUS_HIGH
    margin = limits.get("warn_margin")
    if margin is not None:
        if (high is not None and amount > high - margin) or (low is not None and amount < low + margin):
            return STATUS_WARN
        return STATUS_OK
    warn = limits.get("warn", high * WARN_FRACTION if high is not None else None)
    if warn is not None and amount >= warn:
        return STATUS_WARN
    return STATUS_OK


def analyse(rows: list) -> tuple[dict, dict]:
    """Seneste række med værdi pr. stof + overblik. Rækker skal være nyeste først."""
    latest: dict[int, dict] = {}
    samples: dict[int, dict] = {}
    for row in sorted(rows, key=lambda r: r["sampledate"], reverse=True):
        sample = samples.setdefault(row["sampleid"], {"date": row["sampledate"][:10], "values": 0})
        if row.get("amount") is None:
            continue
        sample["values"] += 1
        latest.setdefault(row["compoundno"], row)

    approved = sorted({s["date"] for s in samples.values() if s["values"]}, reverse=True)
    pending = sorted({s["date"] for s in samples.values() if not s["values"]}, reverse=True)
    pesticides = [r for r in latest.values() if "pesticid" in (r.get("compoundgroup") or "").lower()]
    found = sorted((r for r in pesticides if r.get("attribute") != "<"), key=lambda r: r["amount"], reverse=True)
    return latest, {
        "latest_approved": approved[0] if approved else None,
        "pending": pending,
        "pesticides_analysed": len(pesticides),
        "pesticides_found": found,
    }


def build_messages(rows: list, plant: dict, cfg: dict, updated_at: str) -> list[tuple[str, dict | str]]:
    """Discovery- og state-beskeder til MQTT. Tom liste hvis der ikke er data."""
    latest, summary = analyse(rows)
    if not latest:
        return []

    plant_id = cfg["plant_id"]
    name = cfg["plant_name"] or plant.get("plantname") or f"Anlæg {plant_id}"
    base = f"{cfg['topic_prefix']}/{plant_id}"
    device_id = f"waterquality_jupiter_{plant_id}"
    device = {
        "identifiers": [device_id],
        "name": f"{name} (Jupiter)",
        "manufacturer": "GEUS Jupiter",
        "model": f"Anlæg {plant_id}",
        "configuration_url": f"{API}/drwplant?plantid=eq.{plant_id}",
    }
    origin = {"name": "waterquality", "url": "https://github.com/mrenurg/waterquality"}
    messages: list[tuple[str, dict | str]] = [(f"{base}/status", "online")]

    def sensor(key, label, icon, state, enabled=True, unit=None, device_class=None, numeric=True):
        uid = f"{device_id}_{key}"
        topic = f"{base}/{key}"
        cfg_payload = {
            "name": label,
            "unique_id": uid,
            "default_entity_id": f"sensor.jupiter_{key}",
            "state_topic": topic,
            "value_template": "{{ value_json.value }}",
            "json_attributes_topic": topic,
            "availability_topic": f"{base}/status",
            "icon": icon,
            "device": device,
            "origin": origin,
            "enabled_by_default": enabled,
        }
        if unit:
            cfg_payload["unit_of_measurement"] = unit
        if device_class:
            cfg_payload["device_class"] = device_class
        if numeric and device_class != "date":
            cfg_payload["state_class"] = "measurement"
        messages.append((f"{cfg['discovery_prefix']}/sensor/{uid}/config", cfg_payload))
        messages.append((topic, state))

    for compound_no, row in sorted(latest.items()):
        standard = STANDARD.get(compound_no)
        if standard is None and not cfg["publish_all"]:
            continue
        if standard:
            key, label, icon, limits = standard
        else:
            key, label, icon, limits = slug(row["compound"]), row["compound"], "mdi:flask-outline", {}
            if "pesticid" in (row.get("compoundgroup") or "").lower():
                limits = {"max": PESTICIDE_LIMIT}
        below = row.get("attribute") == "<"
        amount = float(row["amount"])
        state = {
            "value": 0 if (below and cfg["lt_as_zero"]) else number(amount),
            "maaling": f"{row.get('attribute') or ''}{number(amount)} {row.get('unit') or ''}".strip(),
            "under_detektionsgraense": below,
            "status": status(amount, below, limits),
            "proevedato": row["sampledate"][:10],
            "proevested": row.get("purpose"),
            "stof": row["compound"],
            "stofgruppe": row.get("compoundgroup"),
            "compoundno": compound_no,
            "updated_at": updated_at,
        }
        if "max" in limits:
            state["graensevaerdi"] = limits["max"]
        if "target_max" in limits:
            state["maalsaetning_max"] = limits["target_max"]
        if "min" in limits:
            state["graensevaerdi_min"] = limits["min"]
        if limits.get("absent"):
            state["graensevaerdi"] = "ikke målelig"
        unit = UNITS.get((row.get("unit") or "").strip().lower(), row.get("unit"))
        sensor(
            key if standard else f"{key}_{compound_no}",
            label,
            icon,
            state,
            enabled=standard is not None,
            unit=unit,
            device_class="temperature" if compound_no == 1154 else None,
        )

    found = summary["pesticides_found"]
    worst = number(found[0]["amount"]) if found else 0
    pesticide_status = STATUS_OK
    if found:
        total = sum(r["amount"] for r in found)
        if worst > PESTICIDE_LIMIT or total > PESTICIDE_SUM_LIMIT:
            pesticide_status = STATUS_HIGH
        elif worst >= PESTICIDE_LIMIT * WARN_FRACTION:
            pesticide_status = STATUS_WARN
    sensor("pesticider_paavist", "Pesticider påvist", "mdi:sprout", {
        "value": len(found),
        "status": pesticide_status,
        "stoffer": [f"{r['compound']}: {number(r['amount'])} {r['unit']} ({r['sampledate'][:10]})" for r in found],
        "max": worst,
        "analyseret_antal": summary["pesticides_analysed"],
        "graensevaerdi_enkeltstof": PESTICIDE_LIMIT,
        "graensevaerdi_sum": PESTICIDE_SUM_LIMIT,
        "updated_at": updated_at,
    })
    sensor("seneste_proeve", "Seneste godkendte prøve", "mdi:calendar-check", {
        "value": summary["latest_approved"],
        "antal_parametre": len(latest),
        "updated_at": updated_at,
    }, device_class="date", numeric=False)
    sensor("afventer_godkendelse", "Prøver der afventer godkendelse", "mdi:timer-sand", {
        "value": len(summary["pending"]),
        "datoer": summary["pending"],
        "updated_at": updated_at,
    })
    sensor("opdateret", "Jupiter opdateret", "mdi:update", {"value": updated_at},
           device_class="timestamp", numeric=False)
    return messages
