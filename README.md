# Govee H6125 für Home Assistant

Steuert den Govee-LED-Streifen H6125 direkt über Bluetooth – ohne Cloud und ohne Govee-Konto.

> **Stand:** Version 0.1.4, getestet gegen Home Assistant 2026.10 mit einem simulierten Streifen. Der Test an einem
> echten H6125 steht noch aus. Ausgelegt auf Hardware 3.x (z. B. 3.01.10 mit Firmware 3.04.37).

## Funktionen

- **Streifen:** Ein/Aus, Helligkeit, Farbe, Farbtemperatur 2000–9000 K
- **15 Segmente** als einzelne Lichter, dazu Farbverlauf zwischen den Segmenten
- **240 Szenen** der App als Lichteffekte, ganz oben dazu `Basis`: eine feste Farbkombination aus Grün, Blau, Lila und
  Orange (`BASIS_COLORS` in `const.py`)
- **11 Musikmodi** über das Mikrofon im Controller, als Effekte `Music: …`, mit einstellbarer Empfindlichkeit
- **Eigene Effekte und Muster** über die Aktionen `play_diy`, `set_segments` und `play_music`
- Änderungen am Streifen selbst (Taste) erscheinen auch in Home Assistant

Nicht enthalten: der Mal- und Ebenen-Editor („Workshop“) der App. Timer, Wecker und Sonnenaufgang der App ersetzt du
durch Automationen in Home Assistant.

## Voraussetzungen

- Home Assistant hat Zugriff auf Bluetooth (*Einstellungen → Geräte & Dienste → Bluetooth*). Läuft Home Assistant als
  virtuelle Maschine unter Windows, sieht sie das eingebaute Bluetooth des PCs nicht von selbst. Du musst es entweder
  an die VM durchreichen, einen USB-Bluetooth-Stick durchreichen oder den [Proxy](#reichweite-reicht-nicht) verwenden.
- In der Govee-App ist **Gerätesicherheit ausgeschaltet**.
- Die **Govee-App ist geschlossen**: Der Streifen nimmt nur eine Bluetooth-Verbindung an.

## Installation

**HACS:** *⋮ → Benutzerdefinierte Repositories* → `https://github.com/Goliath1984/Govee_Bluetooth_HA`, Typ
*Integration* → installieren → Home Assistant neu starten.
Das geht nur, wenn das Repository öffentlich ist und die Integration im Hauptzweig liegt.

**Von Hand:** `custom_components/govee_h6125` nach `/config/custom_components/` kopieren und neu starten.

Danach wird der Streifen unter *Einstellungen → Geräte & Dienste* gefunden. Falls nicht: *Integration hinzufügen →
Govee H6125*.

## Beispiele

```yaml
# Drei Farben gleichmäßig über den Streifen verteilen
action: govee_h6125.set_segments
target:
  entity_id: light.vitrine
data:
  colors: [[255, 0, 0], [255, 255, 255], [0, 0, 255]]
  brightness_pct: 60
```

```yaml
# Eigener Lauflicht-Effekt
action: govee_h6125.play_diy
target:
  entity_id: light.vitrine
data:
  effect: flow_clockwise
  colors: [[255, 80, 0], [120, 0, 255]]
  speed: 60
```

```yaml
# Feste Farbkombination: eine Farbe je Segment, beginnend am Controller
action: govee_h6125.set_segments
target:
  entity_id: light.vitrine
data:
  colors:
    - [98, 255, 62]  # Segmente 1–3
    - [98, 255, 62]
    - [98, 255, 62]
    - [43, 48, 255]  # Segmente 4–7
    - [43, 48, 255]
    - [43, 48, 255]
    - [43, 48, 255]
    - [139, 0, 255]  # Segmente 8–11
    - [139, 0, 255]
    - [139, 0, 255]
    - [139, 0, 255]
    - [255, 127, 0]  # Segmente 12–15
    - [255, 127, 0]
    - [255, 127, 0]
    - [255, 127, 0]
```

Farbkombinationen lassen sich auch ohne YAML als Home-Assistant-Szene speichern. Nimm dafür nur die 15 Segmente auf,
nicht den ganzen Streifen.

Der Effekt `off` beendet Szene oder Musik und stellt die letzte Farbe wieder her. Mit dem Schalter
**Bluetooth-Verbindung** gibst du den Streifen für die Govee-App frei.

## Reichweite reicht nicht?

Dann kommt ein ESP32 als fertiger ESPHome-**Bluetooth-Proxy** in die Nähe des Streifens:
[`esphome/bluetooth-proxy.yaml`](esphome/bluetooth-proxy.yaml). Home Assistant nimmt automatisch den besseren Empfang;
an dieser Integration ändert sich nichts.

## Fehlersuche

- **Nicht gefunden / nicht verfügbar:** App schließen, Bluetooth am Handy kurz ausschalten, Streifen kurz vom Strom
  nehmen.
- **Sonstiges:** Beim Gerät *Diagnose herunterladen*. Die Datei enthält die letzten Bluetooth-Nachrichten, aber nicht
  die Adresse des Streifens.

## Entwicklung

```
pip install pytest-homeassistant-custom-component
pytest
```

Das Protokoll beschreibt [docs/PROTOCOL.md](docs/PROTOCOL.md). Quellen und Lizenzen: [NOTICE](NOTICE).
