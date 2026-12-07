import json
import os
import re
import sys
from datetime import datetime
from threading import Event

import paho.mqtt.client as mqtt
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

import jupiter

__version__ = "0.3.0"

TARGETS = {"Nitrat (NO3)", "Ammonium (NH4)", "Nitrit (NO2)"}
MEASUREMENT = re.compile(r"[<>]?\s*\d+(?:[.,]\d+)?")
MQTT_TIMEOUT = 15


def extract_values(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    values = {}
    for table in soup.find_all("table"):
        headers = [cell.get_text(strip=True) for cell in table.select("thead th")]
        columns = ("Parameter", "Måling", "Enhed", "Dato")
        if not all(column in headers for column in columns):
            continue
        name_column, value_column, unit_column, date_column = (
            headers.index(column) for column in columns
        )
        for row in table.select("tbody > tr"):
            cells = row.find_all("td", recursive=False)
            if len(cells) <= max(name_column, value_column, unit_column, date_column):
                continue
            name = cells[name_column].get_text(" ", strip=True)
            if name not in TARGETS or name in values:
                continue
            value = " ".join(cells[value_column].get_text(" ", strip=True).split())
            unit = cells[unit_column].get_text(" ", strip=True)
            date = " ".join(cells[date_column].get_text(" ", strip=True).split())
            if not MEASUREMENT.fullmatch(value) or not unit:
                continue
            try:
                datetime.strptime(date, "%d/%m %Y")
            except ValueError:
                continue
            values[name] = {"value": value, "unit": unit, "date": date}
    return values


def publish_many(messages: list, host: str):
    """Publicér flere beskeder over én forbindelse. messages: [(topic, payload)]."""
    connected = Event()
    connection_error = None

    def on_connect(client, userdata, flags, reason_code, properties):
        nonlocal connection_error
        if reason_code.is_failure:
            connection_error = str(reason_code)
        connected.set()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, reconnect_on_failure=False)
    client.on_connect = on_connect
    client.connect_timeout = MQTT_TIMEOUT
    username = os.environ.get("MQTT_USERNAME")
    if username:
        client.username_pw_set(username, os.environ.get("MQTT_PASSWORD", ""))
    if os.environ.get("MQTT_TLS", "false").lower() in ("1", "true", "yes"):
        client.tls_set()

    port = int(os.environ.get("MQTT_PORT", "1883"))
    qos = int(os.environ.get("MQTT_QOS", "1"))
    retain = os.environ.get("MQTT_RETAIN", "true").lower() in ("1", "true", "yes")

    client.connect(host, port, keepalive=60)
    client.loop_start()
    try:
        if not connected.wait(MQTT_TIMEOUT):
            raise TimeoutError("No MQTT connection acknowledgement")
        if connection_error:
            raise RuntimeError(f"MQTT connection refused: {connection_error}")
        pending = []
        for topic, payload in messages:
            body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
            pending.append(client.publish(topic, body, qos, retain))
        for info in pending:
            info.wait_for_publish(timeout=MQTT_TIMEOUT)
            if not info.is_published():
                raise TimeoutError("MQTT publish did not complete")
    finally:
        client.disconnect()
        client.loop_stop()


def publish(payload: dict, host: str, topic: str):
    publish_many([(topic, payload)], host)


def run_mitdrikkevand(source: str, host: str, topic: str, now: str):
    response = requests.get(source, timeout=30)
    response.raise_for_status()
    values = extract_values(response.text)
    if not values:
        raise ValueError("No valid water measurements found")
    payload = {"updated_at": now, "source": source, "values": values}
    publish(payload, host, topic)
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def run_jupiter(cfg: dict, host: str, now: str):
    rows, plant = jupiter.fetch(cfg)
    messages = jupiter.build_messages(rows, plant, cfg, now)
    if not messages:
        raise ValueError(f"No approved Jupiter analyses found for plant {cfg['plant_id']}")
    publish_many(messages, host)
    states = [p for t, p in messages if isinstance(p, dict) and "status" in p and not t.endswith("/config")]
    flagged = sorted({p["stof"] for p in states if p.get("status") in ("advarsel", "overskredet") and "stof" in p})
    print(f"Jupiter {plant.get('plantname')} ({cfg['plant_id']}): {len(rows)} rows, "
          f"{len(messages)} MQTT messages. Advarsel/overskredet: {', '.join(flagged) or 'ingen'}")


def main():
    load_dotenv()
    print(f"waterquality {__version__}")
    host = os.environ.get("MQTT_HOST", "").strip()
    source = os.environ.get("WATERPLANT_URL", "").strip()
    topic = os.environ.get("MQTT_TOPIC", "").strip()
    jupiter_cfg = jupiter.config_from_env()

    missing = []
    if not host:
        missing.append("MQTT_HOST")
    if not jupiter_cfg:
        missing += [name for name, value in (("WATERPLANT_URL", source), ("MQTT_TOPIC", topic)) if not value]
    elif source and not topic:
        missing.append("MQTT_TOPIC")
    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    errors = []
    if source:
        try:
            run_mitdrikkevand(source, host, topic, now)
        except Exception as error:  # noqa: BLE001 - én kilde må ikke stoppe den anden
            errors.append(f"MitDrikkevand: {error}")
    if jupiter_cfg:
        try:
            run_jupiter(jupiter_cfg, host, now)
        except Exception as error:  # noqa: BLE001
            errors.append(f"Jupiter: {error}")
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        if len(errors) == 1 and not (source and jupiter_cfg):
            raise ValueError(errors[0].split(": ", 1)[1])
        raise RuntimeError("; ".join(errors))


if __name__ == "__main__":
    main()
