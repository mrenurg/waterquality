# Waterquality

Waterquality henter drikkevandsmålinger til Home Assistant via MQTT fra to kilder, som kan bruges hver for sig eller sammen:

- **[MitDrikkevand](https://mitdrikkevand.dk/)**: nitrat, ammonium og nitrit. Hver kørsel sender én retained JSON-besked til `MQTT_TOPIC`.
- **[GEUS Jupiter](https://data.geus.dk/JupiterWWW/)** (fra v0.3.0): alle godkendte drikkevandsanalyser for vandværket, typisk 100–170 stoffer, herunder hovedbestanddele, bakterier, tungmetaller, PFAS og pesticider. Sensorerne oprettes automatisk i Home Assistant via MQTT discovery med status i forhold til drikkevandsbekendtgørelsens kvalitetskrav.

Fejler den ene kilde, publiceres den anden stadig, og kørslen afsluttes med fejlkode.

## Konfiguration

| Variabel | Indstilling |
| --- | --- |
| `WATERPLANT_URL` | URL til dit vandværk på MitDrikkevand. Påkrævet, hvis `JUPITER_PLANT_ID` ikke er sat |
| `JUPITER_PLANT_ID` | Vandværkets anlægs-ID i Jupiter, fx `103867`. Se [Jupiter](#geus-jupiter) |
| `MQTT_HOST` | Påkrævet. Brokerens værtsnavn eller IP |
| `MQTT_PORT` | `1883` |
| `MQTT_TOPIC` | Emne til MitDrikkevands retained state, fx `waterquality/state`. Påkrævet sammen med `WATERPLANT_URL` |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | Valgfrie brokeroplysninger |
| `MQTT_TLS` | `false`. Sæt til `true` og angiv brokerens TLS-port ved TLS |
| `MQTT_RETAIN` | `true` |
| `MQTT_QOS` | `1` |

Jupiter har sine egne valgfrie indstillinger:

| Variabel | Indstilling |
| --- | --- |
| `JUPITER_PLANT_NAME` | Navn på enheden i Home Assistant. Hentes ellers fra Jupiter |
| `JUPITER_YEARS` | `3`. Hvor mange års analyser der søges i |
| `JUPITER_PUBLISH_ALL` | `true`. Opret sensorer for alle stoffer. De 34 standardstoffer er aktiveret, resten oprettes deaktiveret og kan slås til i Home Assistant. `false` opretter kun standardstofferne |
| `JUPITER_INCLUDE_RAW` | `false`. Medtag boringskontrol (råvand før behandling) |
| `JUPITER_LT_AS_ZERO` | `true`. Værdier under detektionsgrænsen sendes som `0`. Den præcise måling, fx `<0.01 µg/l`, står altid i attributten `maaling` |
| `JUPITER_TOPIC_PREFIX` | `waterquality/jupiter` |
| `MQTT_DISCOVERY_PREFIX` | `homeassistant` |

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

## GEUS Jupiter

Jupiter er den fællesoffentlige database, som laboratorierne indberetter drikkevandsanalyser til. Waterquality læser det åbne API på `data.geus.dk/gw-jupiter` uden login.

Find dit vandværks anlægs-ID ved at søge på navnet:

```text
https://data.geus.dk/gw-jupiter/drwplant?plantname=ilike.*frederiksberg*&active=eq.1&select=plantid,plantname,plantaddress
```

For hvert stof bruges den seneste prøve med en godkendt værdi fra afgang vandværk, ledningsnet eller taphane. Kommunen godkender prøverne, før værdierne bliver offentlige, så de nyeste prøver kan mangle i nogle uger eller måneder. Sensoren *Prøver der afventer godkendelse* viser, hvor mange det drejer sig om.

Hver sensor har disse attributter:

| Attribut | Indhold |
| --- | --- |
| `maaling` | Den målte værdi med sammenligningstegn og enhed, fx `<0.001 mg/l` |
| `status` | `ok`, `advarsel` (fra 75 % af kravet), `overskredet` eller `ingen_graense` |
| `graensevaerdi` | Kvalitetskrav ved forbrugers taphane, når stoffet har et |
| `proevedato`, `proevested` | Hvornår og hvor prøven er taget |
| `under_detektionsgraense` | `true`, når stoffet ikke kunne måles |

Kvalitetskravene følger drikkevandsbekendtgørelsens bilag 1 (BEK nr. 1272 af 31/10/2025). For bakterier med kravet *ikke målelig* er alt over detektionsgrænsen en overskridelse. pH skal ligge mellem 7,0 og 8,5. Temperaturen bør tilstræbes at være højst 12 °C og kan derfor kun blive gul. Pesticider vurderes mod 0,1 µg/l pr. stof og 0,5 µg/l i alt. Sensoren *Pesticider påvist* tæller de stoffer, der er fundet over detektionsgrænsen.

Udover målingerne oprettes *Seneste godkendte prøve*, *Prøver der afventer godkendelse* og *Jupiter opdateret*.

## GitHub Actions og Renovate

GitHub Actions bygger containeren og kører testene på pull requests og pushes til `main`. En stabil GitHub Release som `v0.3.1` publicerer det offentlige image `ghcr.io/mrenurg/waterquality:0.3.1` til `linux/amd64` og `linux/arm64`. K3s henter imaget uden registry-login.

[Renovate-appen](https://github.com/apps/renovate) bruger `renovate.json` til at oprette pull requests for Python-pakker, Docker-baseimage og GitHub Actions. Opdateringer flettes manuelt efter CI.

## Docker Compose og Portainer

Brug følgende som `compose.yaml` på en Docker-server eller som stack i Portainer. Containeren henter målingerne, publicerer dem til din MQTT-broker og stopper.

```yaml
services:
  waterquality:
    image: ghcr.io/mrenurg/waterquality:0.3.1
    restart: "no"
    environment:
      WATERPLANT_URL: "${WATERPLANT_URL:-}"
      MQTT_TOPIC: "${MQTT_TOPIC:-}"
      JUPITER_PLANT_ID: "${JUPITER_PLANT_ID:-}"
      MQTT_HOST: "${MQTT_HOST:?Angiv MQTT-brokerens adresse}"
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
JUPITER_PLANT_ID=103867
MQTT_USERNAME=example-user
MQTT_PASSWORD='example-password'
```

Udskift eksempelværdierne, og udelad brugernavn og adgangskode, hvis brokeren tillader anonym adgang. Hold den lokale `.env` uden for Git.

```bash
docker compose config --quiet
docker compose run --rm -T waterquality
```

Til daglig kørsel kan Docker-værtens `crontab -e` bruge følgende linje. Den starter kl. 06.12 hver dag i værtens tidszone. Tilpas mappen og stien til Docker efter din installation.

```cron
12 6 * * * cd /opt/waterquality && /usr/bin/docker compose run --rm -T waterquality
```

### Portainer på Docker Standalone

1. Åbn **Stacks → Add stack → Web editor**, og indsæt samme Compose-eksempel.
2. Sæt mindst `MQTT_HOST` og enten `JUPITER_PLANT_ID` eller `WATERPLANT_URL` med `MQTT_TOPIC` under **Environment variables**. Tilføj eventuelt login og TLS-indstillinger. Du kan også bruge **Load variables from .env file**.
3. Vælg **Deploy the stack**. Tjek containerens logs efter kørslen. Status `Exited (0)` betyder, at kørslen er afsluttet med succes.

Stacken kører én gang ved første deployment. Til fast daglig kørsel kan du gemme Compose-filen og en lokal `.env` på Docker-værten og bruge cron-eksemplet ovenfor.

## Daglig kørsel i k3s

[CronJobbet](deploy/k3s/cronjob.yaml) starter en pod hver dag kl. 06.12 i tidszonen `Europe/Copenhagen`. Kommunen godkender prøverne løbende, så en daglig kørsel får nye værdier ind dagen efter, de bliver offentlige. Det kræver Kubernetes 1.27 eller nyere. Brug det eksisterende namespace og de eksisterende secrets, hvis de allerede er oprettet.

```bash
kubectl create namespace waterquality --dry-run=client -o yaml | kubectl apply -f -

kubectl -n waterquality create configmap waterquality-config \
  --from-literal=WATERPLANT_URL='https://mitdrikkevand.dk/waterplants/<ID>' \
  --from-literal=MQTT_HOST=mqtt.example.local \
  --from-literal=MQTT_TOPIC=waterquality/state \
  --from-literal=JUPITER_PLANT_ID=103867 \
  --dry-run=client -o yaml | kubectl apply -f -
```

Udskift `<ID>`, `103867` og `mqtt.example.local` med dine vandværks-ID'er og brokerens adresse. Udelad `WATERPLANT_URL` og `MQTT_TOPIC`, hvis du kun vil bruge Jupiter. Valgfrie MQTT-indstillinger kan tilføjes i samme ConfigMap. Opret også `waterquality-mqtt` af typen `Opaque` med brokerens `MQTT_USERNAME` og `MQTT_PASSWORD`. Ved en broker uden login kan secretet være tomt.

Anvend ServiceAccount og CronJob, når release-workflowet har publiceret imaget:

```bash
kubectl apply -f deploy/k3s/service-account.yaml -f deploy/k3s/cronjob.yaml
job="waterquality-test-$(date +%s)"
kubectl -n waterquality create job --from=cronjob/waterquality-scrape "$job"
kubectl -n waterquality wait --for=condition=complete --timeout=300s "job/$job"
kubectl -n waterquality logs "job/$job"
```

Ved `ImagePullBackOff` viser `kubectl -n waterquality describe pod <pod>` det konkrete registry-svar. Et allerede oprettet job beholder sit gamle image og sin gamle tidsgrænse, når CronJobbet ændres. Med Jupiter tager en kørsel typisk under et minut, men `activeDeadlineSeconds` er hævet til 600 for at give API'et luft. Ved opgradering skal et fastlåst, gammelt job afsluttes, så `concurrencyPolicy: Forbid` tillader næste planlagte kørsel.

## Home Assistant

Forbind MQTT-integrationen til samme broker som k3s. Kopiér [pakken med sensorer](deploy/home-assistant/waterquality.yaml) til `config/packages/waterquality.yaml`. Hvis packages ikke allerede er aktiveret, tilføjes dette under den eksisterende `homeassistant:`-sektion i `configuration.yaml`.

```yaml
homeassistant:
  packages: !include_dir_named packages
```

Pakken dækker MitDrikkevand. Jupiter-sensorerne kræver ingen YAML: de dukker op under **Indstillinger → Enheder → MQTT** som enheden *<vandværk> (Jupiter)* med entiteter som `sensor.jupiter_nitrat`, når jobbet har kørt første gang. [Dashboardet](deploy/home-assistant/dashboard.yaml) viser dem som farvede fliser.

### Dashboard og genopfriskning

[dashboard.yaml](deploy/home-assistant/dashboard.yaml) er et færdigt dashboard med én flise pr. måling grupperet efter stofgruppe. Fliserne er grønne, gule eller røde efter attributten `status`, og nye stoffer kommer automatisk med, når du aktiverer dem i Home Assistant. Det kræver `button-card` og `auto-entities` fra HACS. Indsæt filen i et nyt dashboards råkonfigurationseditor.

Flisen *Hent nye data* starter en ekstra kørsel i k3s. Den bruger [refresh.yaml](deploy/home-assistant/refresh.yaml) og en ServiceAccount fra [refresh-rbac.yaml](deploy/k3s/refresh-rbac.yaml), som kun må læse CronJobbet og oprette Jobs i namespacet `waterquality`. Jobbet bygges ud fra CronJobbets egen skabelon, så image og konfiguration altid er de samme som ved den daglige kørsel. Opsætningen står øverst i de to filer.

Sæt `state_topic` til værdien af `MQTT_TOPIC` på alle fem sensorer. Ved opgradering af en eksisterende installation kan du beholde de lokale sensorers topic og `unique_id`-værdier. Genstart Home Assistant, og brug de fem vandkvalitetssensorer på et dashboard. En råværdi som `< 0,005` vises med grænseværdien `0,005` i den numeriske sensor. Sammenligningstegnet forbliver i MQTT-beskeden. Hvis sensorerne mangler data, kan du lytte på det valgte MQTT-topic fra MQTT-integrationen.
