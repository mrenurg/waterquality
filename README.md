# Waterquality

Waterquality henter målinger for nitrat, ammonium og nitrit fra [MitDrikkevand](https://mitdrikkevand.dk/waterplants/49809). Hver kørsel sender én retained JSON-besked til MQTT. Home Assistant kan læse den seneste besked ved opstart og vise målingerne som sensorer.

## Konfiguration

| Variabel | Standard |
| --- | --- |
| `WATERPLANT_URL` | `https://mitdrikkevand.dk/waterplants/49809` |
| `MQTT_HOST` | Påkrævet. Brokerens værtsnavn eller IP |
| `MQTT_PORT` | `1883` |
| `MQTT_TOPIC` | `waterquality/frederiksberg_soroe/state` |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | Valgfrie brokeroplysninger |
| `MQTT_TLS` | `false`. Sæt til `true` og angiv brokerens TLS-port ved TLS |
| `MQTT_RETAIN` | `true` |
| `MQTT_QOS` | `1` |

Til lokal kørsel kan variablerne sættes i en lokal `.env`. Ved et andet vandværk ændres URL og eventuelt topic. Hvis der ændres topic, skal Home Assistant bruge samme topic.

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
  "updated_at": "2026-02-13T20:36:45+00:00",
  "source": "https://mitdrikkevand.dk/waterplants/49809",
  "values": {
    "Nitrat (NO3)": {"value": "1,30", "unit": "mg/l", "date": "07/10 2025"},
    "Ammonium (NH4)": {"value": "< 0,005", "unit": "mg/l", "date": "07/10 2025"},
    "Nitrit (NO2)": {"value": "0,002", "unit": "mg/l", "date": "07/10 2025"}
  }
}
```

## GitHub Actions og Renovate

GitHub Actions bygger containeren og kører testene på pull requests og pushes til `main`. Når en stabil GitHub Release som `v0.2.1` publiceres, udgiver workflowet `ghcr.io/mrenurg/waterquality-scraper:0.2.1` til `linux/amd64` og `linux/arm64`. Releases og kildekoden er offentlige. Containerpakken har privat adgang. Workflowet kontrollerer pakkens private synlighed før upload. Giv repoet **Write** under pakkens **Manage Actions access**. En eksisterende release kan bygges igen med `gh workflow run build.yml -f release_tag=v0.2.1`.

[Renovate-appen](https://github.com/apps/renovate) bruger `renovate.json` til at oprette pull requests for Python-pakker, Docker-baseimage og GitHub Actions. Opdateringer flettes manuelt efter CI.

## Ugentlig kørsel i k3s

[CronJobbet](deploy/k3s/cronjob.yaml) starter en pod mandag kl. 06.12 i tidszonen `Europe/Copenhagen`. Det kræver Kubernetes 1.27 eller nyere. Brug det eksisterende namespace og de eksisterende secrets, hvis de allerede er oprettet.

```bash
kubectl create namespace waterquality --dry-run=client -o yaml | kubectl apply -f -

kubectl -n waterquality create configmap waterquality-config \
  --from-literal=MQTT_HOST=mqtt.example.local \
  --dry-run=client -o yaml | kubectl apply -f -
```

Udskift `mqtt.example.local` med brokerens adresse. Valgfrie MQTT-indstillinger og `WATERPLANT_URL` kan tilføjes i samme ConfigMap. Opret også følgende to secrets i namespacet:

- `waterquality-mqtt` af typen `Opaque` med brokerens `MQTT_USERNAME` og `MQTT_PASSWORD`. Ved en broker uden login kan secretet være tomt.
- `ghcr-pull-secret` af typen `kubernetes.io/dockerconfigjson` til `ghcr.io`. Brug GitHub-brugernavnet og en klassisk PAT med `read:packages` fra en konto med adgang til pakken. Indlæs legitimationsoplysningerne via dit normale secret-værktøj.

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

Erstat eventuelle tidligere YAML-definitioner for de samme sensorer med denne pakke. Genstart Home Assistant, og brug de fem vandkvalitetssensorer på et dashboard. En råværdi som `< 0,005` vises med grænseværdien `0,005` i den numeriske sensor. Sammenligningstegnet forbliver i MQTT-beskeden. Hvis sensorerne mangler data, kan du lytte på `waterquality/frederiksberg_soroe/state` fra MQTT-integrationen.
