"""Ville affichée par Google (« Archipel de Santorin ») -> aéroport IATA, pays et région.

1. cache SQLite (alimenté par les données publiées de l'agent d'origine) ;
2. sinon, le modèle local propose un code IATA (sortie JSON contrainte) ;
3. le code est validé par la base OurAirports (airportsdata) ; s'il est invalide,
   le modèle reçoit l'erreur et corrige une fois. Pays et région sont ensuite déduits
   du code, jamais inventés.
"""
from __future__ import annotations

import logging

import airportsdata
from babel import Locale
from pydantic import BaseModel

from .store import Store
from .util import norm

log = logging.getLogger("radar.geo")

_AIRPORTS = airportsdata.load("IATA")
_FR = Locale("fr").territories
COUNTRY_FR = {"SX": "Sint Maarten", "HK": "Hong Kong", "MO": "Macao", "CD": "République démocratique du Congo",
              "CG": "Congo", "CI": "Côte d'Ivoire", "BQ": "Bonaire", "CZ": "République tchèque"}

_R = {
    "Canada": "CA", "États-Unis": "US GU MP AS",
    "Mexique": "MX",
    "Caraïbes": "AG AI AW BB BL BM BQ BS CU CW DM DO GD GP HT JM KN KY LC MF MQ MS PR SX TC TT VC VG VI",
    "Amérique centrale": "BZ CR GT HN NI PA SV",
    "Amérique du Sud": "AR BO BR CL CO EC FK GF GY PE PY SR UY VE",
    "Europe": "AD AL AT BA BE BG BY CH CY CZ DE DK EE ES FI FO FR GB GG GI GR HR HU IE IM IS IT JE LI LT LU "
              "LV MC MD ME MK MT NL NO PL PT RO RS RU SE SI SK SM UA VA XK AX SJ",
    "Afrique": "AO BF BI BJ BW CD CF CG CI CM CV DJ DZ EG EH ER ET GA GH GM GN GQ GW KE KM LR LS LY MA MG ML "
               "MR MU MW MZ NA NE NG RE RW SC SD SH SL SN SO SS ST SZ TD TG TN TZ UG YT ZA ZM ZW",
    "Océanie": "AU NZ FJ PF NC PG WS TO VU CK SB KI FM MH NR NU PW TV WF NF",
}
REGION_OF = {c: r for r, codes in _R.items() for c in codes.split()}
NORTH_AFRICA = {"MA", "DZ", "TN", "EG", "LY", "EH"}


def region_for(country_code: str) -> str:
    return REGION_OF.get(country_code, "Asie")   # le reste : Asie (dont Turquie, Géorgie, Moyen-Orient)


def threshold_region(region: str, country_code: str) -> str:
    if region == "Afrique":
        return "Afrique du Nord" if country_code in NORTH_AFRICA else "Afrique subsaharienne"
    return region


def airport(iata: str) -> dict | None:
    return _AIRPORTS.get((iata or "").upper())


# Territoires que la base d'aéroports range sous « US » : on les reconnaît par leur fuseau horaire.
TZ_COUNTRY = {"America/Puerto_Rico": "PR", "America/St_Thomas": "VI", "Pacific/Guam": "GU",
              "Pacific/Saipan": "MP", "Pacific/Pago_Pago": "AS"}


def describe(iata: str) -> dict | None:
    a = airport(iata)
    if not a:
        return None
    cc = TZ_COUNTRY.get(a.get("tz", ""), a["country"])
    return {"iata": iata.upper(), "cc": cc, "country": COUNTRY_FR.get(cc) or _FR.get(cc, cc),
            "region": region_for(cc), "airport": a["name"], "city_en": a["city"]}


class _Item(BaseModel):
    name: str
    iata: str


class _Answer(BaseModel):
    items: list[_Item]


SYSTEM = (
    "Tu es un expert des aéroports. Pour chaque destination affichée par Google Flights (en français), "
    "donne le code IATA à 3 lettres de l'AÉROPORT principal que Google Flights utilise pour cette ville "
    "(un vrai aéroport, pas un code de zone comme PAR, LON ou NYC ; pour une île ou un archipel, son aéroport "
    "principal). Réponds uniquement en JSON."
)


class Geo:
    def __init__(self, store: Store, llm=None):
        self.store, self.llm = store, llm

    def seed(self, deals: list[dict]) -> int:
        """Apprend les correspondances ville -> aéroport déjà publiées (même choix que l'agent d'origine)."""
        n = 0
        for d in deals:
            city, iata = d.get("destCity"), d.get("dest")
            if city and iata and airport(iata) and not self.store.geo_get(norm(city)):
                info = describe(iata)
                self.store.geo_put(norm(city), city, iata, d.get("country") or info["country"],
                                   d.get("region") or info["region"], "reference")
                n += 1
        return n

    def lookup(self, city: str) -> dict | None:
        g = self.store.geo_get(norm(city))
        if not g:
            return None
        info = describe(g["iata"]) or {}
        return {**info, "name": city, "iata": g["iata"], "country": g["country"], "region": g["region"]}

    def resolve(self, cities: list[str], hints: dict[str, str] | None = None, batch: int = 40) -> dict[str, dict]:
        """Renvoie {ville: {iata, country, region, cc}} pour les villes connues ou résolues."""
        out, todo = {}, []
        for c in dict.fromkeys(cities):
            hit = self.lookup(c)
            if hit:
                out[c] = hit
            else:
                todo.append(c)
        if todo and self.llm is None:
            log.warning("géo : %d villes sans modèle disponible, ignorées", len(todo))
            return out
        for i in range(0, len(todo), batch):
            out.update(self._ask(todo[i:i + batch], hints or {}))
        return out

    def _ask(self, cities: list[str], hints: dict[str, str]) -> dict[str, dict]:
        lines = "\n".join(f"- {c}" + (f" (page {hints[c]})" if hints.get(c) else "") for c in cities)
        user = f"Destinations au départ de Montréal :\n{lines}\n\nRéponds avec {{\"items\": [{{\"name\": ..., \"iata\": ...}}]}} en gardant les noms tels quels."
        got: dict[str, dict] = {}
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
        for attempt in range(2):
            ans = self.llm.json(msgs, _Answer, purpose="geo")
            if ans is None:
                break
            bad = []
            for it in ans.items:
                name = next((c for c in cities if norm(c) == norm(it.name)), None)
                info = describe(it.iata.strip().upper())
                if name is None:
                    continue
                if info is None:
                    bad.append(f"{it.name} -> {it.iata} n'est pas un aéroport connu")
                    continue
                got[name] = {**info, "name": name}
                self.store.geo_put(norm(name), name, info["iata"], info["country"], info["region"], "llm")
            missing = [c for c in cities if c not in got]
            if not missing and not bad:
                break
            # boucle d'auto-correction : on renvoie les erreurs au modèle une fois
            msgs += [{"role": "assistant", "content": ans.model_dump_json()},
                     {"role": "user", "content": "Corrige seulement ces destinations :\n" +
                      "\n".join(bad + [f"- {c} (manquante)" for c in missing])}]
        return got
