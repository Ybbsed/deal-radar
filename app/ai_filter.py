from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Sequence

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
)

CATEGORY_RULES: dict[str, str] = {
    "pokemon_tech": (
        "Gesucht: Echte Pokémon Videospiele (GameBoy, GBA, DS, 3DS, Switch), Pokémon Konsolen/Handhelds oder Pokémon Technik. "
        "ABLEHNEN: Sammelkarten/TCG/Booster/PSA, Kleidung/Anzüge/Schuhe/Kostüme, leere Hüllen/OVP, offensichtliche Fakes/Repros, Tausch/Suche."
    ),
    "pokemon": (
        "Gesucht: Pokémon Spiele, Konsolen oder interessantes Pokémon Spielzeug/Plüsch/Sammlungen. "
        "ABLEHNEN: Sammelkarten/TCG/Booster/PSA, jegliche Kleidung/Kinderanzüge/Pyjamas/Schuhe/Textilien, leere Verpackungen, Tausch/Suche."
    ),
    "gaming": (
        "Gesucht: Konsolen (PS2, PS3, Xbox Classic/360, GameCube, Wii, Wii U, Switch 1), Handhelds (GB/GBA/DS/3DS/PSP/Vita), "
        "Spiele, Controller & Gaming-Konvolute. "
        "ABLEHNEN: PS1/N64/SNES/NES, defekte/Bastler-Geräte, leere Hüllen/Kartons, reine FIFA/PES-Massenware, Musik-CDs/Vinyl/Schallplatten, Möbel, Tausch/Suche."
    ),
    "homeserver": (
        "Gesucht: Kompakte, stromsparende Office-/Mini-PCs für Home-Server/Proxmox (Dell OptiPlex Micro, Lenovo ThinkCentre Tiny, "
        "HP EliteDesk/ProDesk Mini, Intel NUC, N100 Mini-PC, Fujitsu Esprimo, Synology/QNAP NAS). "
        "ABLEHNEN: Defekte Geräte, einzelne Netzteile/Kabel/Halterungen/Monitore/Tastaturen, Leergehäuse, alte riesige Tower ohne Wert, Handys/Reparatur-Werbung."
    ),
    "tech": (
        "Gesucht: NUR echte PC-Upgrades oberhalb von Intel i9-9900K + RTX 2080 Ti (11GB) + 32GB RAM + 1.6TB SSD! "
        "Also z. B. RTX 4070 Super/4070 Ti/4080/4090/5070/5080, RX 7900 XT/XTX/9070 XT, Ryzen 7800X3D/9800X3D, AM5-Bundles, 2TB/4TB NVMe SSDs. "
        "ABLEHNEN: Jedes Downgrade (z. B. RTX 3060/3070/4060, alte Mainboards, DDR4, 256GB/512GB SSDs), Laptops, Wasserkühler ohne Karte, Schmuck, Münzen, Mikrofone, Handys, Reparatur-Anzeigen."
    ),
    "books": (
        "Gesucht: Gefragte Bücher-Pakete/Sammlungen (Stephen King, Manga-Reihen wie One Piece/Berserk/usw., beliebte Fantasy/Sci-Fi-Autoren wie Sanderson/Tolkien/Dune/Pratchett/Witcher/Warhammer/Cixin Liu). "
        "ABLEHNEN: Esoterik, Astrologie, Random-Biografien, Kochbücher, Schulbücher, alte Lexika, einzelne unattraktive Bücher, Hörbücher/CDs/DVDs."
    ),
    "bluray": (
        "Gesucht: Attraktive Blu-ray Sammlungen, Konvolute, Boxen, Steelbooks oder 4K UHD Pakete. "
        "ABLEHNEN: Reine DVD-Pakete, leere Hüllen, einzelne Standard-Filme zum Normalpreis, Lockpreise ('ab 1 € pro Stück')."
    ),
    "auctions": (
        "Gesucht: Interessante Liquidierungs-/Insolvenz-/Behörden-Lose (IT, Mini-PCs, Laptops, Gaming, Werkzeug, Restposten-Konvolute) mit echtem Wert oder Flipping-Potenzial bezogen auf den Effektivpreis. "
        "ABLEHNEN: Offensichtlicher Schrott, Defektware, leere Kartons/Paletten, wertloser Kleinmüll."
    ),
}


@dataclass
class AIDecision:
    keep: bool
    reason: str | None = None
    super_hot: bool = False
    super_hot_pitch: str | None = None


def _extract_json_payload(raw_text: str) -> Any:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


class AIGatekeeper:
    """
    Zweistufiger KI-Tuersteher & ULTRA-STRENGER SUPER-HOT Kurator kurz vor Discord:
    - Prueft pro Suchprofil NUR neue Alert-Kandidaten in EINEM gebuendelten Batch-Request.
    - Entscheidet zweistufig:
        1) `keep` (true/false): Ist das Inserat sauber, echt und passend?
        2) `super_hot` (true/false): Ist es ein absoluter Ausnahme-Schnapper (~45-50%+ unter Marktwert,
           sofortiger Flipping-/Kauf-No-Brainer ohne jeden Haken)? Standard: fast immer FALSE!
    - Fail-Open fuer normale Deals (`keep=True`), aber IMMER Fail-Closed fuer `super_hot` (`super_hot=False`),
      damit #super-hot niemals durch einen Ausfall vollgespammt wird.
    """

    def __init__(self, timeout_sec: float = 20.0, max_batch_size: int = 15):
        self.settings = get_settings()
        self.timeout_sec = timeout_sec
        self.max_batch_size = max_batch_size
        self._disabled_for_run = False

    @property
    def is_active(self) -> bool:
        return self.settings.has_ai_gatekeeper and not self._disabled_for_run

    def evaluate_batch(
        self,
        *,
        profile_name: str,
        category: str,
        candidates: Sequence[dict[str, Any]],
    ) -> dict[str, AIDecision]:
        if not candidates:
            return {}

        # Fail-Open fuer keep, aber STRIKT Fail-Closed fuer super_hot!
        decisions: dict[str, AIDecision] = {
            str(c["id"]): AIDecision(keep=True, reason=None, super_hot=False, super_hot_pitch=None)
            for c in candidates
        }

        if not self.is_active:
            return decisions

        for start in range(0, len(candidates), self.max_batch_size):
            chunk = list(candidates[start : start + self.max_batch_size])
            chunk_res = self._call_gemini_batch(profile_name, category, chunk)
            decisions.update(chunk_res)
            if self._disabled_for_run:
                break

        return decisions

    def _build_prompt(self, profile_name: str, category: str, chunk: list[dict[str, Any]]) -> str:
        cat_rule = CATEGORY_RULES.get(
            (category or "").lower(),
            "Behalte nur wirklich passende, preislich attraktive Angebote ohne offensichtlichen Spam oder Lockpreise.",
        )
        compact_items = []
        for c in chunk:
            item = {
                "id": str(c["id"]),
                "platform": c.get("platform"),
                "title": str(c.get("title") or "")[:180],
                "price_eur": c.get("price"),
                "deal_score": c.get("score"),
                "desc": str(c.get("description") or "")[:240],
            }
            if c.get("effective_price") is not None:
                item["effective_price_eur"] = c.get("effective_price")
            compact_items.append(item)

        return (
            "Du bist der strenge Deal-Filter UND Chef-Kurator fuer ein oesterreichisches Schnaeppchen- & Flipping-Radar.\n"
            f"Suchprofil: {profile_name} (Kategorie: {category})\n"
            f"Kategorie-Regeln: {cat_rule}\n\n"
            "=== REGELN FUER `keep` ===\n"
            "Setze `keep: false` bei:\n"
            "- Tausch- oder Suchanzeigen ('Suche...', 'Tausche...')\n"
            "- Lockpreisen / Platzhaltern ('ab 1 €', 'pro Stück', 'Preis auf Anfrage', 'Preisliste', 'macht Angebote')\n"
            "- Leeren Verpackungen / nur OVP / Bastler / Defekt / gewerblicher Reparatur-Werbung\n"
            "- Offensichtlich fachfremdem Beifang oder verbotenen Artikeln laut Kategorie-Regeln.\n\n"
            "=== ULTRA-STRENGE REGELN FUER `super_hot` (EXTREM SELTEN!) ===\n"
            "Der Kanal #super-hot ist fuer den Nutzer ein VIP-Sofort-Alarm. 95% bis 99% aller gueltigen Deals muessen `super_hot: false` bekommen!\n"
            "Ein normal guter oder fairer Deal (z. B. 10-30% unter Marktpreis) ist NIEMALS `super_hot`!\n"
            "Setze `super_hot: true` NUR dann, wenn ALLE folgenden Bedingungen gleichzeitig zutreffen:\n"
            "1) `keep` ist zwingend `true` (100% echt, funktionsfaehig, passend, KEIN Lockpreis, KEIN Defekt/Repro-Verdacht).\n"
            "2) Der Preis (bei Auktionen der `effective_price_eur`) liegt MASSIV unter dem realen oesterreichischen/europaeischen Gebraucht-Marktwert "
            "(mindestens ~45-50% Ersparnis ODER ein klarer Sofort-Flip mit >40-50 € sicherem Reingewinn bzw. extremer Sammler-Unterpreisung).\n"
            "   Beispiele fuer echtes `super_hot: true`:\n"
            "   - Echte RTX 4070 Super funktionierend fuer 250-320 € (Marktwert ~480-550 €)\n"
            "   - Original Pokemon HeartGold/Smaragd/Platin komplett fuer 15-35 € (Marktwert 100-180 €)\n"
            "   - Funktionierende Switch OLED / New 3DS XL mit Spielen fuer <= 90 €\n"
            "   - Grosser Marken-Mini-PC (OptiPlex/ThinkCentre i5 8./10. Gen+) fuer <= 50 €\n"
            "   - Umfangreiches Manga-/Buecher-/Gaming-Konvolut mit offensichtlich massivem Weiterverkaufswert zum Bruchteilpreis.\n"
            "3) Es gibt KEINE Zweifel am Lieferumfang (z. B. unklare 'viele Teile', unlesbarer Preis oder fragwuerdiger Text -> IMMER `super_hot: false`).\n"
            "4) Ein einzelnes billiges 5-10 € Standard-Spiel oder einzelnes Buch ist fast NIE `super_hot`, ausser es ist eine teure Raritaet (>40 € Marktwert).\n\n"
            "Antworte AUSSCHLIESSLICH mit einem JSON-Array im exakten Format:\n"
            '[{"id": "<id>", "keep": true, "super_hot": false, "reason": "Kurzer 1-Zeiler (max 12 Woerter)", "super_hot_pitch": null}]\n'
            "- Bei `super_hot: true` schreibe in `super_hot_pitch` eine knappe, glasklare Begruendung mit geschaetztem Marktwert vs. Angebotspreis (max 22 Woerter).\n"
            "- Bei `super_hot: false` setze `super_hot_pitch` auf null.\n\n"
            f"Inserate:\n{json.dumps(compact_items, ensure_ascii=False)}"
        )

    def _call_gemini_batch(
        self,
        profile_name: str,
        category: str,
        chunk: list[dict[str, Any]],
    ) -> dict[str, AIDecision]:
        prompt = self._build_prompt(profile_name, category, chunk)
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 1536,
                "responseMimeType": "application/json",
            },
        }

        models_to_try: list[str] = [self.settings.gemini_model]
        for fb in FALLBACK_MODELS:
            if fb not in models_to_try:
                models_to_try.append(fb)

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.settings.gemini_api_key or "",
        }

        resp_json: dict[str, Any] | None = None
        used_model = self.settings.gemini_model

        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                for model_name in models_to_try:
                    url = f"{GEMINI_API_BASE}/{model_name}:generateContent"
                    resp = client.post(url, headers=headers, json=payload)

                    if resp.status_code == 200:
                        resp_json = resp.json()
                        used_model = model_name
                        break
                    if resp.status_code == 404:
                        logger.debug("Gemini Modell '%s' nicht gefunden (404), versuche Fallback.", model_name)
                        continue
                    if resp.status_code == 429:
                        logger.warning(
                            "Gemini API Rate-Limit (429) erreicht - KI-Gatekeeper pausiert fuer diesen Lauf (Fail-Open)."
                        )
                        self._disabled_for_run = True
                        return {}
                    if resp.status_code in (401, 403):
                        logger.error(
                            "Gemini API-Key ungueltig/abgelehnt (HTTP %s) - KI-Gatekeeper deaktiviert (Fail-Open).",
                            resp.status_code,
                        )
                        self._disabled_for_run = True
                        return {}

                    logger.warning("Gemini API HTTP %s (%s) - Fail-Open.", resp.status_code, model_name)
                    return {}
        except httpx.HTTPError as exc:
            logger.warning("Gemini API Netzwerkfehler (%s) - Fail-Open.", exc)
            return {}

        if not resp_json:
            logger.warning("KI-Gatekeeper: Kein Gemini-Modell erreichbar (%s) - Fail-Open.", ", ".join(models_to_try))
            return {}

        try:
            parts = resp_json["candidates"][0]["content"]["parts"]
            raw_text = "".join(str(p.get("text") or "") for p in parts)
            parsed = _extract_json_payload(raw_text)
            if isinstance(parsed, dict):
                for v in parsed.values():
                    if isinstance(v, list):
                        parsed = v
                        break
            if not isinstance(parsed, list):
                logger.warning("Gemini Antwort war kein JSON-Array (%s) - Fail-Open.", type(parsed).__name__)
                return {}

            out: dict[str, AIDecision] = {}
            kept_n = 0
            dropped_n = 0
            hot_n = 0
            for entry in parsed:
                if not isinstance(entry, dict) or "id" not in entry:
                    continue
                eid = str(entry["id"])
                keep = bool(entry.get("keep", True))
                # Sicherheit: super_hot kann niemals True sein, wenn keep False ist
                is_hot = bool(keep and entry.get("super_hot", False))
                reason = str(entry.get("reason") or "").strip()[:140] or None
                pitch = str(entry.get("super_hot_pitch") or "").strip()[:220] or None
                if not is_hot:
                    pitch = None
                out[eid] = AIDecision(keep=keep, reason=reason, super_hot=is_hot, super_hot_pitch=pitch)
                if keep:
                    kept_n += 1
                    if is_hot:
                        hot_n += 1
                else:
                    dropped_n += 1

            logger.info(
                "KI-Gatekeeper (%s) | '%s' | geprueft: %d -> behalten: %d, aussortiert: %d, SUPER-HOT: %d",
                used_model,
                profile_name,
                len(chunk),
                kept_n,
                dropped_n,
                hot_n,
            )
            return out
        except Exception as exc:
            logger.warning("Gemini Antwort konnte nicht geparst werden (%s) - Fail-Open.", exc)
            return {}
