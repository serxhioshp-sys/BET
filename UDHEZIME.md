# Touchline: përdorim dhe publikim

Faqja dhe API-ja shërbehen nga i njëjti server. Në publikim përdoruesit hapin vetëm adresën publike që jep hosti; nuk kanë nevojë për `localhost`. Çdo lojtar ka llogari e bilanc më vete. Krijimi i llogarisë kërkon emër përdoruesi dhe fjalëkalim (minimumi 8 shenja); llogaria nis me 0 AL dhe pret miratimin e administratorit. Administratori hyn me emrin `admin` dhe kodin `SERXHOBET`; ai mund të miratojë llogari, shohë gjithë bastet dhe shtojë kredi te llogaria e zgjedhur.

## Publikimi me Netlify

Netlify nuk ekzekuton `server.py` (Python). Prandaj në Netlify e njëjta API ekzekutohet nga `netlify/server/index.ts` (Netlify Server, Node 24), dhe faqja shërbehet nga dosja `public/`. Llogaritë, bilancet, bastet dhe sesionet ruhen në Netlify Database (Postgres). Tabelat krijohen automatikisht gjatë publikimit nga migrimet në `netlify/database/migrations/`.

- Kodi i administratorit merret nga variabla `PAPERPLAY_ACCESS_CODE` (nëse nuk vendoset, përdoret `SERXHOBET`).
- Kontrolli i shëndetit: `/healthz`.
- Zhvillim lokal me Netlify: `netlify dev --port 8889`.

## Publikimi me Render (alternativë)

Projekti përmban `Dockerfile` dhe `render.yaml` për shërbim Docker, ruajtje të përhershme të gjendjes dhe konfigurim të kodit të hyrjes.

1. Ngarko dosjen e projektit në një repository GitHub.
2. Në Render, krijo një Blueprint të ri dhe lidhe me atë repository.
3. Render lexon `render.yaml`. Vendos `SERXHOBET` si vlerë të `PAPERPLAY_ACCESS_CODE` kur kërkohet.
4. Pasi shërbimi të bëhet gati, shpërndaj URL-në HTTPS që jep Render.

Konfigurimi përdor një databazë SQLite në disk të përhershëm që të mos humbasin llogaritë, bilancet dhe bastet pas rinisjes/publikimit. Ky disk kërkon shërbim Render me pagesë. Mos e ndrysho në një shërbim pa disk të përhershëm, përndryshe skedari i bilancit mund të humbasë gjatë rinisjes.

## Nisja lokale për zhvillim

```sh
cd /home/serxho/Projects/paperplay
python3 server.py
```

(`server.py` tani shërben faqen nga `public/index.html`.)

Pastaj hape `http://localhost:8000`. Kjo adresë është vetëm për përdorim në kompjuterin ku po punon serveri; përdoruesit e faqes së publikuar përdorin URL-në publike.

Llogaritë, bilancet dhe bastet ruhen në `paperplay.sqlite3` lokalisht. Në publikim, `PAPERPLAY_DB_FILE` e drejton databazën te disku i përhershëm. Për rezultate live, serveri duhet të ketë qasje dalëse në internet te API-ja e ESPN.

Fleta pranon deri në 20 ndeshje për një kombinim. Shumëzuesi është prodhimi i kuotave dhe duhet të fitojnë të gjitha zgjedhjet. Çdo përdorues sheh historikun e vet; administratori sheh historikun e të gjithëve.

Ky është simulim me kredi virtuale, pa para reale.
