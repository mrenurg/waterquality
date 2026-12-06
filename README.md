# Waterquality

Waterquality henter målinger for nitrat, ammonium og nitrit fra [MitDrikkevand](https://mitdrikkevand.dk/). Hver kørsel sender én retained JSON-besked til MQTT. Home Assistant kan læse den seneste besked ved opstart og vise målingerne som sensorer.

## Konfiguration

| Variabel | Indstilling |
| --- | --- |
| `WATERPLANT_URL` | Påkrævet. URL til dit vandværk på MitDrikkevand |
| `MQTT_HOST` | Påkrævet. Brokerens værtsnavn eller IP |
| `MQTT_PORT` | `1883` |
| `MQTT_TOPIC` | Påkrævet. Emne til retained state, fx `waterquality/state` |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | Valgfrie brokeroplysninger |
| `MQTT_TLS` | `false`. Sæt til `true` og angiv brokerens TLS-port ved TLS |
| `MQTT_RETAIN` | `true` |
| `MQTT_QOS` | `1` |

Til lokal kørsel kan variablerne sættes i en lokal `.env`. Sæt URL, broker og topic før første kørsel. Home Assistant skal abonnere på det valgte topic.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python scraper.py
```

Hver måling indeholder råværdi, enhed og måledato. `updated_at` er tidspunktet for scraperens kørsel.

```json
{
  "updated_at": "2025-05-12T08:00:00+00:00",
  "source": "https://example.com/waterplants/example",
  "values": {
    "Nitrat (NO3)": {"value": "2,40", "unit": "mg/l", "date": "15/04 2025"},
    "Ammonium (NH4)": {"value": "< 0,005", "unit": "mg/l", "date": "15/04 2025"},
    "Nitrit (NO2)": {"value": "0,003", "unit": "mg/l", "date": "15/04 2025"}
  }
}
```

## GitHub Actions og Renovate

GitHub Actions bygger containeren og kører testene på pull requests og pushes til `main`. En stabil GitHub Release som `v0.2.2` publicerer det offentlige image `ghcr.io/mrenurg/waterquality:0.2.2` til `linux/amd64` og `linux/arm64`. K3s henter imaget uden registry-login.

[Renovate-appen](https://github.com/apps/renovate) bruger `renovate.json` til at oprette pull requests for Python-pakker, Docker-baseimage og GitHub Actions. Opdateringer flettes manuelt efter CI.

## Docker Compose og Portainer

Brug følgende som `compose.yaml` på en Docker-server eller som stack i Portainer. Containeren henter målingerne, publicerer dem til din MQTT-broker og stopper.

```yaml
services:
  waterquality:
    image: ghcr.io/mrenurg/waterquality:0.2.2
    restart: "no"
    environment:
      WATERPLANT_URL: "${WATERPLANT_URL:?Angiv vandværkets URL}"
      MQTT_HOST: "${MQTT_HOST:?Angiv MQTT-brokerens adresse}"
      MQTT_TOPIC: "${MQTT_TOPIC:?Angiv MQTT-topic}"
      MQTT_PORT: "${MQTT_PORT:-1883}"
      MQTT_USERNAME: "${MQTT_USERNAME:-}"
      MQTT_PASSWORD: "${MQTT_PASSWORD:-}"
      MQTT_TLS: "${MQTT_TLS:-false}"
      MQTT_RETAIN: "${MQTT_RETAIN:-true}"
      MQTT_QOS: "${MQTT_QOS:-1}"
```

### Docker Compose

Opret en lokal `.env` ved siden af `compose.yaml`, og indsæt dine værdier. Du kan også angive de almindelige indstillinger direkte under `environment` i Compose-filen.

```dotenv
WATERPLANT_URL=https://mitdrikkevand.dk/waterplants/<ID>
MQTT_HOST=mqtt.example.local
MQTT_TOPIC=waterquality/state
MQTT_USERNAME=example-user
MQTT_PASSWORD='example-password'
```

Udskift eksempelværdierne, og udelad brugernavn og adgangskode, hvis brokeren tillader anonym adgang. Hold den lokale `.env` uden for Git.

```bash
docker compose config --quiet
docker compose run --rm -T waterquality
```

Til ugentlig kørsel kan Docker-værtens `crontab -e` bruge følgende linje. Den starter mandag kl. 06.12 i værtens tidszone. Tilpas mappen og stien til Docker efter din installation.

```cron
12 6 * * 1 cd /opt/waterquality && /usr/bin/docker compose run --rm -T waterquality
```

### Portainer på Docker Standalone

1. Åbn **Stacks → Add stack → Web editor**, og indsæt samme Compose-eksempel.
2. Sæt mindst `WATERPLANT_URL`, `MQTT_HOST` og `MQTT_TOPIC` under **Environment variables**. Tilføj eventuelt login og TLS-indstillinger. Du kan også bruge **Load variables from .env file**.
3. Vælg **Deploy the stack**. Tjek containerens logs efter kørslen. Status `Exited (0)` betyder, at kørslen er afsluttet med succes.

Stacken kører én gang ved første deployment. Til fast ugentlig kørsel kan du gemme Compose-filen og en lokal `.env` på Docker-værten og bruge cron-eksemplet ovenfor.

## Ugentlig kørsel i k3s

[CronJobbet](deploy/k3s/cronjob.yaml) starter en pod mandag kl. 06.12 i tidszonen `Europe/Copenhagen`. Det kræver Kubernetes 1.27 eller nyere. Brug det eksisterende namespace og de eksisterende secrets, hvis de allerede er oprettet.

```bash
kubectl create namespace waterquality --dry-run=client -o yaml | kubectl apply -f -

kubectl -n waterquality create configmap waterquality-config \
  --from-literal=WATERPLANT_URL='https://mitdrikkevand.dk/waterplants/<ID>' \
  --from-literal=MQTT_HOST=mqtt.example.local \
  --from-literal=MQTT_TOPIC=waterquality/state \
  --dry-run=client -o yaml | kubectl apply -f -
```

Udskift `<ID>` og `mqtt.example.local` med dit vandværks ID og brokerens adresse. Valgfrie MQTT-indstillinger kan tilføjes i samme ConfigMap. Opret også `waterquality-mqtt` af typen `Opaque` med brokerens `MQTT_USERNAME` og `MQTT_PASSWORD`. Ved en broker uden login kan secretet være tomt.

Anvend ServiceAccount og CronJob, når release-workflowet har publiceret imaget:

```bash
kubectl apply -f deploy/k3s/service-account.yaml -f deploy/k3s/cronjob.yaml
job="waterquality-test-$(date +%s)"
kubectl -n waterquality create job --from=cronjob/waterquality-scrape "$job"
kubectl -n waterquality wait --for=condition=complete --timeout=300s "job/$job"
kubectl -n waterquality logs "job/$job"
```

Ved `ImagePullBackOff` viser `kubectl -n waterquality describe pod <pod>` det konkrete registry-svar. Et allerede oprettet job beholder sit gamle image og sin gamle tidsgrænse, når CronJobbet ændres. Ved opgradering skal et fastlåst, gammelt job afsluttes, så `concurrencyPolicy: Forbid` tillader næste planlagte kørsel.

## Home Assistant

Forbind MQTT-integrationen til samme broker som k3s. Kopiér [pakken med sensorer](deploy/home-assistant/waterquality.yaml) til `config/packages/waterquality.yaml`. Hvis packages ikke allerede er aktiveret, tilføjes dette under den eksisterende `homeassistant:`-sektion i `configuration.yaml`.

```yaml
homeassistant:
  packages: !include_dir_named packages
```

Sæt `state_topic` til værdien af `MQTT_TOPIC` på alle fem sensorer. Ved opgradering af en eksisterende installation kan du beholde de lokale sensorers topic og `unique_id`-værdier. Genstart Home Assistant, og brug de fem vandkvalitetssensorer på et dashboard. En råværdi som `< 0,005` vises med grænseværdien `0,005` i den numeriske sensor. Sammenligningstegnet forbliver i MQTT-beskeden. Hvis sensorerne mangler data, kan du lytte på det valgte MQTT-topic fra MQTT-integrationen.
