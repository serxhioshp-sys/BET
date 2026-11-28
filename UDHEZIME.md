# Touchline: përdorim dhe publikim

Faqja dhe API-ja shërbehen nga i njëjti server. Në publikim përdoruesit hapin vetëm adresën publike që jep hosti, p.sh. `https://touchline.onrender.com`; nuk kanë nevojë për `localhost`. Faqja i dërgon kërkesat te API-ja në të njëjtin domain. Bilanci dhe bastet ndahen mes të gjithë përdoruesve që hyjnë me kod.

## Publikimi me Render

Projekti përmban `Dockerfile` dhe `render.yaml` për shërbim Docker, ruajtje të përhershme të gjendjes dhe konfigurim të kodit të hyrjes.

1. Ngarko dosjen e projektit në një repository GitHub.
2. Në Render, krijo një Blueprint të ri dhe lidhe me atë repository.
3. Render lexon `render.yaml`. Vendos `SERXHOBET` si vlerë të `PAPERPLAY_ACCESS_CODE` kur kërkohet.
4. Pasi shërbimi të bëhet gati, shpërndaj URL-në HTTPS që jep Render.

Konfigurimi përdor disk të përhershëm që të mos humbasin bilanci dhe bastet pas rinisjes/publikimit. Ky disk kërkon shërbim Render me pagesë. Mos e ndrysho në një shërbim pa disk të përhershëm, përndryshe skedari i bilancit mund të humbasë gjatë rinisjes.

## Nisja lokale për zhvillim

```sh
cd /home/serxho/Projects/paperplay
python3 server.py
```

Pastaj hape `http://localhost:8000`. Kjo adresë është vetëm për përdorim në kompjuterin ku po punon serveri; përdoruesit e faqes së publikuar përdorin URL-në publike.

Gjendja ruhet në `paperplay-data.json` lokalisht. Në publikim, `PAPERPLAY_DATA_FILE` e drejton te disku i përhershëm. Për rezultate live, serveri duhet të ketë qasje dalëse në internet te API-ja e ESPN.

Ky është simulim me kredi virtuale, pa para reale.
