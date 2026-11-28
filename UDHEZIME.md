# Si të hapet Touchline

Faqja tani përdor një server të përbashkët: të gjithë që hyjnë në të njëjtin server shohin të njëjtin bilanc dhe të njëjtat baste. Të dhënat ruhen te `paperplay-data.json`. Rezultatet e ESPN rifreskohen në server çdo 5 sekonda.

## Nisja në këtë kompjuter

Në terminal, nga dosja e projektit:

```sh
cd /home/serxho/Projects/paperplay
python3 server.py
```

Hape `http://localhost:8000` në shfletues dhe përdor kodin `SERXHOBET`.

## Qasje nga pajisjet e tjera

Pajisjet në të njëjtin Wi-Fi mund të hapin `http://IP-ADRESA-E-KOMPJUTERIT:8000`. Serveri duhet të vazhdojë të punojë. Për përdorues në vende të ndryshme, serveri duhet publikuar në një host dhe lidhja duhet mbrojtur me HTTPS; kodi dhe bilanci i përbashkët nuk bëhen publikë automatikisht nga kjo dosje lokale.

Bilanci është i përbashkët, përfshirë shtimin e kredive dhe bastet e çdo përdoruesi. Ky është demonstrim me kredi virtuale, pa para reale.
