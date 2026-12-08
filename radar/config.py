"""Paramètres de l'agent : mêmes sources et mêmes règles que l'agent Radar Vols en production.

Tout ce qui influence les résultats est ici, en un seul endroit, pour pouvoir le
comparer ligne à ligne avec les consignes de l'agent d'origine.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# ---------------------------------------------------------------- Vols
# Pages Google Flights Explorer balayées (étape 1).
EXPLORE_PAGES: dict[str, list[str]] = {
    "YUL": ["anywhere", "Europe", "Africa", "Asia", "Caribbean", "South%20America",
            "Mexico", "Central%20America", "Canada", "Oceania"],
    "YQB": ["anywhere", "Europe", "Caribbean", "Mexico", "South%20America"],
    "YOW": ["anywhere", "Europe", "Caribbean", "Mexico", "South%20America"],
    "BTV": ["anywhere"],
    "PBG": ["anywhere"],
}
EXPLORE_URL = "https://www.google.com/travel/explore?q=Flights%20from%20{origin}%20to%20{region}&curr=CAD&hl=fr&gl=CA"

# Ce que le titre de la page doit contenir pour chaque région demandée (« Montréal vers Europe | Explorer »).
EXPLORE_TITLE: dict[str, str | None] = {
    "anywhere": None, "Europe": "Europe", "Africa": "Afrique", "Asia": "Asie",
    "Caribbean": "Caraïbes", "South%20America": "Amérique du Sud", "Mexico": "Mexique",
    "Central%20America": "Amérique centrale", "Canada": "Canada", "Oceania": "Océanie",
}

ORIGIN_CITY = {"YUL": "Montréal", "YQB": "Québec", "YOW": "Ottawa", "BTV": "Burlington", "PBG": "Plattsburgh"}
ORIGIN_NOTE = {"BTV": "Départ de Burlington, Vermont.", "PBG": "Départ de Plattsburgh, New York."}
LOW_COST_BAGS = ("Flair", "Arajet", "Allegiant", "Breeze", "Spirit", "Frontier")
BAGS_NOTE = "Bagages en supplément."

REGIONS = ("Europe", "Afrique", "Asie", "Caraïbes", "Mexique", "Amérique centrale",
           "Amérique du Sud", "États-Unis", "Canada", "Océanie")

# Repères de prix aller-retour en $ CA (étape 2, liste B).
THRESHOLDS = {
    "Canada": 300, "États-Unis": 300, "Mexique": 450, "Caraïbes": 450,
    "Amérique centrale": 550, "Europe": 700, "Amérique du Sud": 800,
    "Afrique du Nord": 800, "Afrique subsaharienne": 1100, "Asie": 1300, "Océanie": 1500,
}

FLIGHT_RECHECK_MAX = 20         # liste A
FLIGHT_NEW_MAX = 30             # liste B
FLIGHT_RECHECK_SOON_DAYS = 10   # départ dans moins de 10 jours -> revérifier
STALE_HOURS = 40                # lastSeenAt de plus de 40 h -> revérifier
FLIGHT_MIN_LEAD_DAYS = 5        # liste B : pas de départ dans moins de 5 jours
FLIGHT_MAX_MINUTES = 30 * 60    # itinéraires de plus de 30 h exclus
FLIGHT_MAX_STOPS = 2            # 3 escales et plus exclus
ROUTE_BETTER_BY = 0.10          # route déjà active : seulement si >= 10 % moins cher
MIN_PER_REGION = 2
FLIGHT_MIN_PCT = 15             # seuil de publication
FLIGHT_EXPIRE_LEAD_DAYS = 3
FLIGHT_EXPIRE_UNSEEN_DAYS = 4
MAX_ACTIVE_PER_ROUTE = 1
MAX_ACTIVE_PER_DEST = 2
MAX_ACTIVE_FLIGHTS = 60
SIGNAL_TOLERANCE = 0.10         # prix GF <= prix annoncé + 10 % sans tendance -> « À vérifier »

# Sites d'aubaines (étape 1B) : pistes à vérifier, jamais des prix publiés tels quels.
SIGNAL_SITES = [
    {"source": "YULdeals", "origin": "YUL", "url": "https://www.yuldeals.com/"},
    {"source": "YOWdeals", "origin": "YOW", "url": "https://www.yowdeals.com/"},
    {"source": "Flytrippers", "origin": "YUL", "url": "https://flytrippers.com/fr/aubaines-vols/montreal/"},
]
SIGNAL_DOMAINS = ("yuldeals.com", "yowdeals.com", "flytrippers.com")
SIGNAL_MAX_AGE_DAYS = 4

# ---------------------------------------------------------------- Hôtels
# (requête Google, ville affichée sur la page) — dans cet ordre, numérotées de 0 à 24.
HOTEL_CITIES: list[tuple[str, str]] = [
    ("Montréal", "Montréal"), ("Québec", "Québec"), ("Toronto", "Toronto"),
    ("Vancouver", "Vancouver"), ("Ottawa", "Ottawa"), ("Calgary", "Calgary"),
    ("Edmonton", "Edmonton"), ("Winnipeg", "Winnipeg"), ("Halifax", "Halifax"),
    ("Victoria Colombie-Britannique", "Victoria"), ("Banff", "Banff"), ("Jasper", "Jasper"),
    ("Whistler", "Whistler"), ("Niagara Falls Ontario", "Niagara Falls"),
    ("Mont-Tremblant", "Mont-Tremblant"), ("Kelowna", "Kelowna"), ("Saskatoon", "Saskatoon"),
    ("Regina", "Regina"), ("Saint-Jean de Terre-Neuve", "St. John's"),
    ("Charlottetown", "Charlottetown"), ("Moncton", "Moncton"), ("Sherbrooke", "Sherbrooke"),
    ("Saguenay", "Saguenay"), ("Kingston Ontario", "Kingston"), ("Tofino", "Tofino"),
]
HOTEL_URL = "https://www.google.com/travel/search?q={q}&curr=CAD&hl=fr&gl=CA"
HOTEL_WINDOW = (12, 45)         # vendredis entre aujourd'hui + 12 et + 45 jours
HOTEL_FRIDAYS = 5
HOTEL_RECHECK_MAX = 30
HOTEL_NEW_MAX = 60
HOTEL_NEW_PER_CITY = 4
HOTEL_MIN_REVIEWS = 100
HOTEL_MIN_RATING = 3.5
HOTEL_MIN_PCT = 20
HOTEL_MIN_LEAD_DAYS = 3
HOTEL_EXPIRE_UNSEEN_DAYS = 5
MAX_ACTIVE_PER_CITY = 5
MAX_ACTIVE_HOTELS = 100

PROVINCES = {
    "QC": "Québec", "ON": "Ontario", "BC": "Colombie-Britannique", "AB": "Alberta",
    "MB": "Manitoba", "SK": "Saskatchewan", "NS": "Nouvelle-Écosse", "NB": "Nouveau-Brunswick",
    "PE": "Île-du-Prince-Édouard", "NL": "Terre-Neuve-et-Labrador",
    "YT": "Yukon", "NT": "Territoires du Nord-Ouest", "NU": "Nunavut",
}

# ---------------------------------------------------------------- Publication
SITE_URL = "https://nguefackuriel.github.io/radar-vols-montreal/"
SITE_REPO = "nguefackuriel/radar-vols-montreal"
# data.json publié par l'agent en production (référence du mode ombre).
REFERENCE_DATA_URL = "https://raw.githubusercontent.com/nguefackuriel/radar-vols-montreal/main/data.json"
KEEP_EXPIRED_DAYS = 21
EMAIL_STELLA = "stellakarl2001@gmail.com"
EMAIL_URIEL = "nguefackuriel@gmail.com"


@dataclass
class Settings:
    """Réglages d'exécution (variables d'environnement, voir .env.example)."""

    mode: str = field(default_factory=lambda: _env("RADAR_MODE", "shadow"))  # shadow | live
    data_dir: Path = field(default_factory=lambda: Path(_env("RADAR_DATA_DIR", "./data")))
    reports_dir: Path = field(default_factory=lambda: Path(_env("RADAR_REPORTS_DIR", "./reports")))
    tz: str = "America/Toronto"

    llm_backend: str = field(default_factory=lambda: _env("LLM_BACKEND", "vllm"))   # vllm | ollama
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "http://localhost:8000/v1"))
    llm_model: str = field(default_factory=lambda: _env("LLM_SERVED_NAME", "qwen"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY", "local"))
    llm_wait_s: int = field(default_factory=lambda: int(_env("LLM_WAIT_SECONDS", "1200") or 1200))

    headless: bool = field(default_factory=lambda: _env("BROWSER_HEADLESS", "0") == "1")
    proxy: str = field(default_factory=lambda: _env("BROWSER_PROXY"))
    chromium_path: str = field(default_factory=lambda: _env("CHROMIUM_PATH"))
    pause_s: float = field(default_factory=lambda: float(_env("BROWSER_PAUSE_SECONDS", "1.5") or 1.5))

    git_token: str = field(default_factory=lambda: _env("GIT_TOKEN"))
    git_name: str = field(default_factory=lambda: _env("GIT_AUTHOR_NAME", "Uriel Nguefack Yefou"))
    git_email: str = field(default_factory=lambda: _env(
        "GIT_AUTHOR_EMAIL", "74467653+nguefackuriel@users.noreply.github.com"))
    site_repo: str = field(default_factory=lambda: _env("SITE_REPO", SITE_REPO))
    reports_repo: str = field(default_factory=lambda: _env("REPORTS_REPO", "nguefackuriel/radar-vols-agent"))

    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST", "smtp.gmail.com"))
    smtp_port: int = field(default_factory=lambda: int(_env("SMTP_PORT", "465") or 465))
    smtp_user: str = field(default_factory=lambda: _env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("SMTP_PASSWORD"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "radar.db"

    @property
    def profile_dir(self) -> Path:
        return self.data_dir / "browser-profile"

    def run_dir(self, day: str) -> Path:
        p = self.data_dir / "runs" / day
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def live(self) -> bool:
        return self.mode == "live"
