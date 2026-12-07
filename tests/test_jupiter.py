import json
import unittest
from datetime import date
from unittest.mock import Mock, patch

import jupiter
from scraper import main

CFG = {
    "plant_id": 103867,
    "plant_name": "",
    "years": 3,
    "publish_all": True,
    "include_raw": False,
    "lt_as_zero": True,
    "topic_prefix": "waterquality/jupiter",
    "discovery_prefix": "homeassistant",
}
PLANT = {"plantid": 103867, "plantname": "Frederiksberg Vandværk"}
PEST = "Pesticider, nedbrydningsprodukter og beslægtede stoffer"


def row(sample, cno, compound, amount, date_, unit="mg/l", attribute=None, group="Kemiske hovedbestanddele"):
    return {
        "sampleid": sample, "compoundno": cno, "compound": compound, "compoundgroup": group,
        "attribute": attribute, "amount": amount, "unit": unit,
        "sampledate": f"{date_}T10:00:00", "purpose": "Drikkevandskontrol, udtaget ved forbrugers taphane",
    }


ROWS = [
    # Ny prøve uden godkendte værdier endnu
    row(3, 246, "Nitrat", None, "2026-11-17"),
    row(2, 246, "Nitrat", 1.7, "2026-08-20"),
    row(2, 13, "pH", 8.4, "2026-08-20", unit="pH", group="Tilstandsparametre"),
    row(2, 1154, "Temperatur", 21.4, "2026-08-20", unit="grader C", group="Tilstandsparametre"),
    row(2, 1229, "Escherichia coli", 1, "2026-08-20", unit="antal/100 ml", attribute="<",
        group="Mikrobiologiske parametre"),
    row(1, 246, "Nitrat", 2.0, "2026-03-04"),
    row(1, 312, "Jern", 0.13, "2026-03-04"),
    row(1, 675, "Glyphosat", 0.01, "2026-03-04", unit="µg/l", attribute="<", group=PEST),
    row(1, 1655, "N,N-Dimethylsulfamid", 0.08, "2026-03-04", unit="µg/l", group=PEST),
]


def by_topic(messages):
    return {topic: payload for topic, payload in messages}


class StatusTest(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(jupiter.status(1.7, False, {"max": 50}), "ok")
        self.assertEqual(jupiter.status(30, False, {"max": 50}), "ok")
        self.assertEqual(jupiter.status(37.5, False, {"max": 50}), "advarsel")
        self.assertEqual(jupiter.status(100, False, {"max": 200}), "ok")
        self.assertEqual(jupiter.status(51, False, {"max": 50}), "overskredet")
        self.assertEqual(jupiter.status(0.01, True, {"max": 0.001}), "ok")
        self.assertEqual(jupiter.status(5, False, {}), "ingen_graense")

    def test_not_measurable_parameters(self):
        self.assertEqual(jupiter.status(1, True, {"absent": True}), "ok")
        self.assertEqual(jupiter.status(2, False, {"absent": True}), "overskredet")

    def test_ph_range(self):
        limits = jupiter.STANDARD[13][3]
        self.assertEqual(jupiter.status(7.6, False, limits), "ok")
        self.assertEqual(jupiter.status(8.4, False, limits), "advarsel")
        self.assertEqual(jupiter.status(6.9, False, limits), "overskredet")

    def test_temperature_is_only_a_target(self):
        self.assertEqual(jupiter.status(21.4, False, jupiter.STANDARD[1154][3]), "advarsel")


class MessagesTest(unittest.TestCase):
    def setUp(self):
        self.messages = by_topic(jupiter.build_messages(ROWS, PLANT, CFG, "2026-12-07T13:00:00+01:00"))
        self.base = "waterquality/jupiter/103867"

    def test_uses_latest_approved_value_and_reports_pending_samples(self):
        nitrat = self.messages[f"{self.base}/nitrat"]
        self.assertEqual(nitrat["value"], 1.7)
        self.assertEqual(nitrat["proevedato"], "2026-08-20")
        self.assertEqual(nitrat["graensevaerdi"], 50)
        self.assertEqual(nitrat["status"], "ok")
        pending = self.messages[f"{self.base}/afventer_godkendelse"]
        self.assertEqual((pending["value"], pending["datoer"]), (1, ["2026-11-17"]))
        self.assertEqual(self.messages[f"{self.base}/seneste_proeve"]["value"], "2026-08-20")

    def test_below_detection_is_zero_but_keeps_the_measurement(self):
        ecoli = self.messages[f"{self.base}/e_coli"]
        self.assertEqual(ecoli["value"], 0)
        self.assertEqual(ecoli["maaling"], "<1 antal/100 ml")
        self.assertTrue(ecoli["under_detektionsgraense"])
        self.assertEqual(ecoli["status"], "ok")

    def test_discovery_config(self):
        cfg = self.messages["homeassistant/sensor/waterquality_jupiter_103867_nitrat/config"]
        self.assertEqual(cfg["default_entity_id"], "sensor.jupiter_nitrat")
        self.assertEqual(cfg["unit_of_measurement"], "mg/L")
        self.assertEqual(cfg["state_topic"], f"{self.base}/nitrat")
        self.assertTrue(cfg["enabled_by_default"])
        self.assertEqual(cfg["device"]["name"], "Frederiksberg Vandværk (Jupiter)")
        self.assertNotIn("unit_of_measurement",
                         self.messages["homeassistant/sensor/waterquality_jupiter_103867_ph/config"])
        extra = self.messages["homeassistant/sensor/waterquality_jupiter_103867_n_n_dimethylsulfamid_1655/config"]
        self.assertFalse(extra["enabled_by_default"])
        self.assertEqual(self.messages[f"{self.base}/n_n_dimethylsulfamid_1655"]["graensevaerdi"], 0.1)
        for topic, payload in self.messages.items():
            if topic.endswith("/config"):
                json.dumps(payload)

    def test_pesticide_summary(self):
        pest = self.messages[f"{self.base}/pesticider_paavist"]
        self.assertEqual(pest["value"], 1)
        self.assertEqual(pest["max"], 0.08)
        self.assertEqual(pest["status"], "advarsel")
        self.assertEqual(pest["analyseret_antal"], 2)

    def test_standard_only(self):
        messages = by_topic(jupiter.build_messages(ROWS, PLANT, dict(CFG, publish_all=False), "x"))
        self.assertNotIn(f"{self.base}/n_n_dimethylsulfamid_1655", messages)
        self.assertIn(f"{self.base}/jern", messages)

    def test_no_values_publishes_nothing(self):
        self.assertEqual(jupiter.build_messages([ROWS[0]], PLANT, CFG, "x"), [])


class FetchTest(unittest.TestCase):
    @patch("jupiter.requests.get")
    def test_query(self, get):
        get.return_value = Mock(json=Mock(side_effect=[ROWS, [PLANT]]))
        rows, plant = jupiter.fetch(CFG, today=date(2026, 12, 7))
        params = get.call_args_list[0].kwargs["params"]
        self.assertEqual(params["plantid"], "eq.103867")
        self.assertEqual(params["sampledate"], "gte.2023-12-08")
        self.assertEqual(params["purpose"], "not.ilike.Boring*")
        self.assertEqual(plant["plantname"], "Frederiksberg Vandværk")


class MainTest(unittest.TestCase):
    @patch.dict("os.environ", {"MQTT_HOST": "broker", "JUPITER_PLANT_ID": "103867"}, clear=True)
    @patch("scraper.load_dotenv")
    @patch("scraper.publish_many")
    @patch("jupiter.fetch", return_value=(ROWS, PLANT))
    def test_jupiter_alone_needs_no_mitdrikkevand_settings(self, fetch, publish_many, load_dotenv):
        main()
        messages = publish_many.call_args.args[0]
        self.assertIn("waterquality/jupiter/103867/nitrat", by_topic(messages))

    @patch.dict(
        "os.environ",
        {"MQTT_HOST": "broker", "JUPITER_PLANT_ID": "103867", "MQTT_TOPIC": "waterquality/state",
         "WATERPLANT_URL": "https://example.com/waterplants/example"},
        clear=True,
    )
    @patch("scraper.load_dotenv")
    @patch("scraper.publish_many")
    @patch("scraper.requests.get", return_value=Mock(text="<html>Service unavailable</html>"))
    @patch("jupiter.fetch", return_value=(ROWS, PLANT))
    def test_one_failing_source_does_not_block_the_other(self, fetch, get, publish_many, load_dotenv):
        with self.assertRaisesRegex(RuntimeError, "MitDrikkevand: No valid water measurements"):
            main()
        self.assertEqual(publish_many.call_count, 1)
        self.assertIn("waterquality/jupiter/103867/nitrat", by_topic(publish_many.call_args.args[0]))

    @patch.dict("os.environ", {"MQTT_HOST": "broker", "JUPITER_PLANT_ID": "Frederiksberg"}, clear=True)
    @patch("scraper.load_dotenv")
    def test_plant_id_must_be_numeric(self, load_dotenv):
        with self.assertRaisesRegex(ValueError, "JUPITER_PLANT_ID"):
            main()


if __name__ == "__main__":
    unittest.main()
