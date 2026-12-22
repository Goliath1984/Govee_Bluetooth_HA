# H6125: Bluetooth-Protokoll

Gilt für Controller mit Hardware 3.x (Protokollkennung `10/x`), hier Firmware 3.04.37 / Hardware 3.01.10. Ältere
H6125 mit Hardware 1.x sprechen einen anderen Dialekt, den diese Integration nicht unterstützt.

**Quellen:** Community-Analysen (siehe [NOTICE](../NOTICE)), darunter dekompilierte App-Klassen und Mitschnitte
verwandter Modelle. Die Zuordnung zu Hardware 3.01.10 ist daraus abgeleitet und noch nicht an einem echten Gerät
bestätigt.

**Abgleich mit der Govee-App 7.8.12:** Der Programmcode der App ist verschlüsselt (Packer „Virbox“) und wurde nicht
ausgewertet. Die offen beiliegenden Daten bestätigen 50 Licht-ICs für das H6125 sowie alle 90 Szenen, für die die App
eine eigene H6125-Variante mitbringt: Code, Typ und Inhalt sind bytegleich mit `scenes.json`,
ebenso die übrigen 34 Szenen dieser Datei. Die Befehle selbst
lassen sich daraus nicht bestätigen.

## Verbindung

| Zweck | UUID |
|---|---|
| Schreiben (ohne Antwort) | `00010203-0405-0607-0809-0a0b0c0d2b11` |
| Benachrichtigungen | `00010203-0405-0607-0809-0a0b0c0d2b10` |
| Verschlüsselungsmarke (optional) | `00010203-0405-0607-0809-0a0b0c0d2b12` |

Der Streifen nimmt eine Verbindung zugleich an und trennt sie, wenn es still wird; deshalb alle 2 s `AA 01`.

Jeder Frame hat 20 Byte: Inhalt, Nullen, zuletzt das XOR aller Bytes davor. `33` = Befehl, `AA` = Abfrage,
`A3` = Upload, `EE` = Meldung des Streifens. Auf Befehle antwortet er mit `33 <opcode> <status>`, `00` = angenommen.

## Befehle

| Funktion | Bytes |
|---|---|
| Ein / Aus | `33 01 01` / `33 01 00` |
| Helligkeit (0–100) | `33 04 <%>` |
| Farbe | `33 05 15 01 <R G B> 00 00 00 00 00 <Maske LE16>` |
| Farbtemperatur (2000–9000 K) | `33 05 15 01 FF FF FF <Kelvin BE16> <R G B des Weißtons> <Maske LE16>` |
| Segmenthelligkeit | `33 05 15 02 <%> <Maske LE16>` |
| Szene | `33 05 04 <Code LE16>` |
| DIY-Effekt | `33 05 0A <Platz LE16>` |
| Musik | `33 05 13 <Modus> <Empfindlichkeit 0–99> [ruhig] [feste Farbe 0/1] [R G B]` |
| Farbverlauf zwischen Segmenten | `33 A3 <0/1>` |

Die Maske hat ein Bit je Segment, Bit 0 = Segment 1; alle 15 = `FF 7F`.

An Hardware 3.01.10 beobachtet: Bei Segmenthelligkeit 0 glimmen die LEDs weiter. Ein Segment wird deshalb mit der Farbe
`00 00 00` ausgeschaltet.

## Abfragen

`AA 01` Strom, `AA 04` Helligkeit, `AA 05 01` Modus, `AA 06` Firmware, `AA 07 03` Hardware, `AA A3` Farbverlauf,
`AA A5 <1–5>` je drei Segmente als `<Helligkeit R G B>`.

## Uploads

Szenen, DIY-Effekte und einige Musikmodi werden vor dem Startbefehl übertragen:

```
A3 <Index> <17 Byte> <XOR>      Index 0, 1, 2 …, der letzte Frame hat FF
Nutzlast: 01 <Anzahl Frames> <Typ> <Inhalt …>
```

Typ `01`/`02` = Szene (Inhalt aus dem Szenenkatalog), `04` = DIY `<Familie> <Variante> <Tempo> <Palettenlänge>
<RGB …>`, `41` = Musikmodus. Nach dem letzten Frame bestätigt der Streifen mit `A3 <Typ> <Status>` (bei `41`
steht der Status ein Byte später). Erst danach folgt der Startbefehl.

## Verschlüsselung

Neuere Firmware kann eine Sitzung verschlüsseln. Beginnt die Marke in `2b12` mit `01` oder `02`, ist das zweite Byte
die Version: 0 = keine, 1 = unterstützt, 2 = nicht unterstützt. Bei Version 1 wird jeder Frame mit AES-128-ECB
(Byte 0–15) und RC4 (Byte 16–19) verschlüsselt. Den Sitzungsschlüssel liefert `E7 01`, bestätigt wird er mit `E7 02`.
