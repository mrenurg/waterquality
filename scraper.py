import json
import os
import re
from datetime import datetime
from threading import Event

import paho.mqtt.client as mqtt
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

DEFAULT_WATERPLANT_URL = "https://mitdrikkevand.dk/waterplants/49809"
DEFAULT_MQTT_TOPIC = "waterquality/frederiksberg_soroe/state"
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


def publish(payload: dict, host: str, topic: str):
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
        info = client.publish(topic, json.dumps(payload, ensure_ascii=False), qos, retain)
        info.wait_for_publish(timeout=MQTT_TIMEOUT)
        if not info.is_published():
            raise TimeoutError("MQTT publish did not complete")
    finally:
        client.disconnect()
        client.loop_stop()


def main():
    load_dotenv()
    host = os.environ.get("MQTT_HOST")
    if not host:
        raise ValueError("MQTT_HOST is missing. Set it in .env or environment.")
    source = os.environ.get("WATERPLANT_URL", DEFAULT_WATERPLANT_URL)
    topic = os.environ.get("MQTT_TOPIC", DEFAULT_MQTT_TOPIC)
    response = requests.get(source, timeout=30)
    response.raise_for_status()
    values = extract_values(response.text)
    if not values:
        raise ValueError("No valid water measurements found")

    payload = {
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": source,
        "values": values,
    }
    publish(payload, host, topic)
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
