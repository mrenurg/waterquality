import unittest
from unittest.mock import Mock, patch

from scraper import extract_values, main

TABLE = """
<table>
  <thead>
    <tr>
      <th>Parameter</th><th></th><th>Måling</th><th>Grænseværdi</th>
      <th>Enhed</th><th>Dato</th><th>Forrige måling</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>Ammonium (NH4)</td><td></td><td>&lt; 0,005</td><td>&lt;= 0,050</td>
      <td>mg/l</td><td>04/03 2026</td><td>0,006</td>
    </tr>
    <tr>
      <td>Nitrit (NO2)</td><td></td><td></td><td>&lt;= 0,100</td>
      <td>mg/l</td><td>04/03 2026</td><td>0,002</td>
    </tr>
    <tr>
      <td>Nitrat (NO3)</td><td></td><td>1,60</td><td></td>
      <td>mg/l</td><td>20/08 2026</td><td>1,30</td>
    </tr>
  </tbody>
</table>
"""


class ScraperTest(unittest.TestCase):
    def test_reads_current_measurements_from_their_own_rows(self):
        self.assertEqual(
            extract_values(TABLE),
            {
                "Ammonium (NH4)": {"value": "< 0,005", "unit": "mg/l", "date": "04/03 2026"},
                "Nitrat (NO3)": {"value": "1,60", "unit": "mg/l", "date": "20/08 2026"},
            },
        )

    @patch.dict("os.environ", {"MQTT_HOST": "broker"})
    @patch("scraper.publish")
    @patch("scraper.requests.get", return_value=Mock(text="<html>Service unavailable</html>"))
    def test_empty_result_does_not_replace_retained_mqtt_state(self, get, publish):
        with self.assertRaisesRegex(ValueError, "No valid water measurements"):
            main()
        get.return_value.raise_for_status.assert_called_once()
        publish.assert_not_called()
