from __future__ import annotations

from typing import TYPE_CHECKING

from app.adapters.base import BasePlatformAdapter, RawListing, ScanResult

if TYPE_CHECKING:
    from app.models import SearchProfile


class MockAdapter(BasePlatformAdapter):
    """
    Realistischer Test-Adapter fuer Oesterreich (keine echten HTTP-Requests).
    Simuliert ueber aufeinanderfolgende Scan-Ticks:
      - Baseline-Inserate (inkl. Ausschluss-Keywords zum Testen der Filter)
      - Neue Top-Deals ab Tick >= 1
      - Preissenkungen bei bestehenden Inseraten ab Tick >= 1 (fuer price_history & Price-Drop-Alerts)
      - Verschwundene Inserate ab Tick >= 1 (nach 3 missed_scans -> removed_or_sold)
    """

    platform_name = "mock"

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        cat = (profile.category or "sonstiges").lower()

        if cat == "pokemon":
            items = self._pokemon_items(scan_tick)
        elif cat == "gaming":
            items = self._gaming_items(scan_tick)
        elif cat == "tech":
            items = self._tech_items(scan_tick)
        else:
            items = self._generic_items(profile.id, scan_tick)

        return ScanResult(listings=items, is_complete=True, status="ok")

    def fetch_detail(self, listing: RawListing) -> RawListing:
        if not listing.description_short:
            listing.description_short = (
                f"Privatverkauf aus {listing.location or 'Oesterreich'}. "
                f"Zustand: {listing.condition or 'Gebraucht'}. Abholung oder PayLivery moeglich."
            )
        return listing

    def _pokemon_items(self, tick: int) -> list[RawListing]:
        # Preis sinkt ab tick >= 1 von 145 auf 99 EUR -> loest Price-Drop-Alert & price_history aus
        etb_price = 145.0 if tick == 0 else 99.0

        items = [
            RawListing(
                platform="mock",
                external_id="mock-pkmn-101",
                title="Pokemon 151 Booster Bundle OVP Deutsch Sealed",
                price=38.0,
                location="1020 Wien",
                condition="Neu / OVP",
                shipping_available=True,
                url="https://example.invalid/mock/pkmn-101",
                image_url="https://placehold.co/400x300/1e293b/f8fafc?text=Pokemon+151",
                description_short="Original verpackt, direkt aus Sammlung in Wien. Versand per PayLivery.",
            ),
            RawListing(
                platform="mock",
                external_id="mock-pkmn-102",
                title="Pokemon Glurak ex SIR 199/165 Deutsch Near Mint",
                price=etb_price,
                location="8010 Graz",
                condition="Neuwertig",
                shipping_available=True,
                url="https://example.invalid/mock/pkmn-102",
                image_url="https://placehold.co/400x300/1e293b/f8fafc?text=Glurak+ex+SIR",
                description_short="Boosterfrisch in Sleeve & Toploader, sauberer Zustand.",
            ),
            RawListing(
                platform="mock",
                external_id="mock-pkmn-103",
                title="Pokemon Sammlung 450 Karten inkl. Holos ohne OVP Gebrauchsspuren",
                price=55.0,
                location="4020 Linz",
                condition="Gebraucht",
                shipping_available=False,
                url="https://example.invalid/mock/pkmn-103",
                image_url="https://placehold.co/400x300/1e293b/f8fafc?text=Sammlung+450",
                description_short="Kellerfund mit Gebrauchsspuren, ohne OVP, nur Selbstabholung in Linz.",
            ),
            RawListing(
                platform="mock",
                external_id="mock-pkmn-104",
                title="Pokemon Top Trainer Box Karmesin & Purpur Sealed",
                price=64.0,
                location="5020 Salzburg",
                condition="Neu / OVP",
                shipping_available=True,
                url="https://example.invalid/mock/pkmn-104",
                image_url="https://placehold.co/400x300/1e293b/f8fafc?text=ETB+Sealed",
                description_short="Ungeoeffnete ETB auf Deutsch, tierfreier Nichtraucherhaushalt.",
            ),
            # Sollte durch exclude_keywords ("leer", "verpackung") herausgefiltert werden:
            RawListing(
                platform="mock",
                external_id="mock-pkmn-excl",
                title="Pokemon 151 Top Trainer Box LEER nur Verpackung",
                price=12.0,
                location="1100 Wien",
                condition="Gebraucht",
                shipping_available=True,
                url="https://example.invalid/mock/pkmn-excl",
                description_short="Nur die leere Box ohne Booster.",
            ),
        ]

        # Inserat pkmn-105 ist nur bei tick == 0 da -> verschwindet ab tick >= 1 (nach 3 missed_scans = sold)
        if tick == 0:
            items.append(
                RawListing(
                    platform="mock",
                    external_id="mock-pkmn-105",
                    title="Pokemon Display Entwicklungen in Paldea Deutsch OVP",
                    price=110.0,
                    location="3100 St. Poelten",
                    condition="Neu / OVP",
                    shipping_available=True,
                    url="https://example.invalid/mock/pkmn-105",
                    image_url="https://placehold.co/400x300/1e293b/f8fafc?text=Display+OVP",
                    description_short="Schnaeppchen wegen Sammlungsaufloesung.",
                )
            )

        # Neuer Top-Deal taucht ab tick >= 1 auf
        if tick >= 1:
            items.append(
                RawListing(
                    platform="mock",
                    external_id="mock-pkmn-106",
                    title="Pokemon Nachtara VMAX Alt Art Deutsch Mint",
                    price=42.0,
                    location="6020 Innsbruck",
                    condition="Neuwertig",
                    shipping_available=True,
                    url="https://example.invalid/mock/pkmn-106",
                    image_url="https://placehold.co/400x300/1e293b/f8fafc?text=Nachtara+Deal",
                    description_short="Sofort abzugeben, Versand aus Tirol inklusive.",
                )
            )

        return items

    def _gaming_items(self, tick: int) -> list[RawListing]:
        switch_price = 215.0 if tick == 0 else 175.0

        items = [
            RawListing(
                platform="mock",
                external_id="mock-game-201",
                title="Nintendo Switch OLED Weiss + Mario Kart 8 + OVP",
                price=switch_price,
                location="1070 Wien",
                condition="Sehr gut",
                shipping_available=True,
                url="https://example.invalid/mock/game-201",
                image_url="https://placehold.co/400x300/0f172a/38bdf8?text=Switch+OLED",
                description_short="Wenig bespielt, Schutzfolie seit Tag 1 drauf, inkl. Rechnung.",
            ),
            RawListing(
                platform="mock",
                external_id="mock-game-202",
                title="Nintendo Switch OLED Neon Blau/Rot Konsole",
                price=245.0,
                location="8020 Graz",
                condition="Gut",
                shipping_available=True,
                url="https://example.invalid/mock/game-202",
                image_url="https://placehold.co/400x300/0f172a/38bdf8?text=Switch+Neon",
                description_short="Komplett mit Dock, HDMI-Kabel und Netzteil.",
            ),
            RawListing(
                platform="mock",
                external_id="mock-game-203",
                title="Nintendo Switch OLED Zelda Edition ohne OVP",
                price=230.0,
                location="4040 Linz",
                condition="Gebraucht",
                shipping_available=False,
                url="https://example.invalid/mock/game-203",
                image_url="https://placehold.co/400x300/0f172a/38bdf8?text=Zelda+OLED",
                description_short="Funktioniert einwandfrei, leichte Gebrauchsspuren, ohne OVP.",
            ),
            # Wird durch exclude_keywords ("defekt", "bastler") gefiltert:
            RawListing(
                platform="mock",
                external_id="mock-game-excl",
                title="Nintendo Switch OLED Defekt fuer Bastler Displaybruch",
                price=65.0,
                location="9020 Klagenfurt",
                condition="Defekt",
                shipping_available=True,
                url="https://example.invalid/mock/game-excl",
                description_short="Startet nicht mehr, fuer Bastler.",
            ),
        ]

        if tick == 0:
            items.append(
                RawListing(
                    platform="mock",
                    external_id="mock-game-204",
                    title="Nintendo Switch OLED + 3 Spiele Schnaeppchen",
                    price=160.0,
                    location="5020 Salzburg",
                    condition="Sehr gut",
                    shipping_available=True,
                    url="https://example.invalid/mock/game-204",
                    image_url="https://placehold.co/400x300/0f172a/38bdf8?text=Switch+Bundle",
                    description_short="Brauche Platz, daher guenstig abzugeben.",
                )
            )

        return items

    def _tech_items(self, tick: int) -> list[RawListing]:
        gpu_price = 490.0 if tick == 0 else 415.0

        items = [
            RawListing(
                platform="mock",
                external_id="mock-tech-301",
                title="NVIDIA RTX 4070 Super 12GB ASUS Dual OVP",
                price=gpu_price,
                location="1030 Wien",
                condition="Neuwertig",
                shipping_available=True,
                url="https://example.invalid/mock/tech-301",
                image_url="https://placehold.co/400x300/111827/10b981?text=RTX+4070+Super",
                description_short="Kaufdatum Ende 2025 bei oesterreichischem Haendler, inkl. Rechnung.",
            ),
            RawListing(
                platform="mock",
                external_id="mock-tech-302",
                title="MSI RTX 4070 Super Ventus 2X 12GB",
                price=540.0,
                location="4600 Wels",
                condition="Sehr gut",
                shipping_available=True,
                url="https://example.invalid/mock/tech-302",
                image_url="https://placehold.co/400x300/111827/10b981?text=MSI+4070S",
                description_short="Nur fuer Gaming genutzt, nie uebertaktet.",
            ),
            RawListing(
                platform="mock",
                external_id="mock-tech-303",
                title="Gigabyte RTX 4070 Super Windforce OC",
                price=510.0,
                location="8010 Graz",
                condition="Gut",
                shipping_available=False,
                url="https://example.invalid/mock/tech-303",
                image_url="https://placehold.co/400x300/111827/10b981?text=Gigabyte+4070S",
                description_short="Kann vor Ort getestet werden.",
            ),
        ]

        if tick >= 1:
            items.append(
                RawListing(
                    platform="mock",
                    external_id="mock-tech-304",
                    title="RTX 4070 Super Founders Edition OVP",
                    price=385.0,
                    location="1190 Wien",
                    condition="Sehr gut",
                    shipping_available=True,
                    url="https://example.invalid/mock/tech-304",
                    image_url="https://placehold.co/400x300/111827/10b981?text=RTX+FE+Deal",
                    description_short="Umstieg auf Laptop, daher guenstig abzugeben.",
                )
            )

        return items

    def _generic_items(self, profile_id: int, tick: int) -> list[RawListing]:
        return [
            RawListing(
                platform="mock",
                external_id=f"mock-gen-{profile_id}-1",
                title="Test-Inserat Marktplatz Oesterreich",
                price=45.0 if tick == 0 else 35.0,
                location="1010 Wien",
                condition="Gut",
                shipping_available=True,
                url=f"https://example.invalid/mock/gen-{profile_id}-1",
                description_short="Generisches Test-Inserat fuer benutzerdefinierte Watchlists.",
            )
        ]
