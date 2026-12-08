# Radar Vols — agent IA open source

Agent qui repère chaque jour des **billets d'avion aller-retour nettement sous leur prix habituel**
au départ de Montréal (YUL) et des aéroports voisins (Québec, Ottawa, Burlington, Plattsburgh),
et des **hôtels en rabais dans 25 villes du Canada**. Les résultats alimentent la page publique
[nguefackuriel.github.io/radar-vols-montreal](https://nguefackuriel.github.io/radar-vols-montreal/).

Cette version tourne entièrement sur **un serveur avec un GPU de 48 Go**, avec un modèle à poids
ouverts (**Qwen3.8-27B en FP8**, licence Apache 2.0) servi par **vLLM**. Aucun appel à une API
payante : 0 $ de jetons, quel que soit le nombre d'exécutions.

## Ce qui est démontré

| Compétence | Où |
|---|---|
| Orchestration d'agent en graphe d'états (LangGraph) | `radar/graph.py` |
| Agent à outils (ReAct) avec garde-fous : domaines autorisés, validation de chaque fait par le code, erreurs renvoyées au modèle pour auto-correction | `radar/signals.py` |
| Gestion du contexte : les pages déjà lues sont retirées du contexte (compaction) pour tenir dans 32 k jetons | `radar/llm.py` |
| Sorties JSON contraintes par grammaire (vLLM `json_schema`) + validation Pydantic + boucle de correction | `radar/geo.py`, `radar/llm.py` |
| Extraction auto-réparatrice : si Google change sa mise en page, le modèle relit la page et chaque ligne est vérifiée dans le texte | `radar/flights.py` |
| Séparation stricte jugement / calcul : le modèle ne produit jamais un prix ; tout chiffre publié est lu sur Google | `radar/rules.py` |
| Évaluation en production (« mode ombre ») contre l'agent d'origine, rapport quotidien | `radar/compare.py`, `reports/` |
| Observabilité : chaque appel au modèle est journalisé (durée, jetons) | `radar/store.py` |
| Déploiement reproductible : Docker Compose, GPU partagé libéré après chaque exécution | `docker-compose.yml`, `scripts/` |

## Architecture

```mermaid
flowchart LR
  subgraph GPU["Serveur GPU 48 Go"]
    V["vLLM<br/>Qwen3.8-27B-FP8"]
  end
  subgraph A["Agent (LangGraph)"]
    S[sync] --> F[scan_flights<br/>Explorer ×28] --> G[read_signals<br/>agent à outils] --> SF[select_flights<br/>ville → aéroport] --> VF[verify_flights]
    VF --> H[scan_hotels<br/>25 villes] --> SH[select_hotels] --> VH[verify_hotels] --> U[update_db] --> P[publish] --> N[notify] --> R[report]
  end
  G -. appels d'outils .-> V
  SF -. JSON contraint .-> V
  F -. réparation .-> V
  F & VF & H & VH --> B["Chromium (Playwright, Xvfb)<br/>Google Flights / Hôtels"]
  G --> W["YULdeals · YOWdeals · Flytrippers"]
  P --> GH["data.json → GitHub Pages"]
  N --> M["courriels (mode réel)"]
```

**Ce que fait le modèle** (le jugement) : lire les sites d'aubaines et en tirer des pistes vérifiables,
associer une ville affichée par Google (« Archipel de Santorin ») au bon aéroport (JTR), réparer une
extraction cassée.

**Ce que fait le code** (l'exactitude) : les mêmes scripts JavaScript que l'agent d'origine pour lire
Google, le même encodeur de liens Google Flights, les mêmes règles de sélection, de confirmation
(« actuellement bas » et ≥ 15 % pour un vol, ≥ 20 % pour un hôtel), d'expiration et de plafonds.

## Mêmes résultats que l'agent d'origine

Les règles sont reprises une à une (`radar/config.py` les regroupe toutes). Ce qui est vérifié par les tests :

- les liens Google Flights générés sont **identiques** à ceux des 123 vols publiés ;
- le calendrier des hôtels (vendredi choisi pour chaque ville) reproduit **toutes** les dates
  utilisées par la production sur les 6 derniers jours ;
- pays et région déduits du code IATA coïncident avec ceux publiés pour chaque vol ;
- l'export `data.json` est **octet pour octet** celui de la production à partir des mêmes données ;
- l'état publié par la production est un point fixe des règles d'expiration et de variété ;
- les quatre scripts JavaScript tournent dans un vrai Chromium et donnent les formats attendus.

Deux exécutions ne peuvent pas être identiques à l'octet près : les prix de Google bougent d'une minute
à l'autre et l'agent d'origine choisit ses candidats avec un peu de latitude. C'est pourquoi on mesure
l'écart chaque jour en **mode ombre** : les deux agents partent du même état à 8 h 23, l'agent open source
n'envoie rien, et un rapport compare les nouveautés, les expirations et revérifie aussitôt chaque écart.
On bascule quand les rapports montrent que les deux agents trouvent les mêmes aubaines.

## Installation sur le serveur

Prérequis : pilote NVIDIA récent, Docker avec le NVIDIA Container Toolkit, environ 60 Go de disque.

```bash
git clone https://github.com/nguefackuriel/radar-vols-agent.git
cd radar-vols-agent
bash scripts/check-server.sh        # diagnostic : système, sudo, GPU, Docker, disque, réseau
```

Si Docker n'est pas installé et que ton compte a sudo (Ubuntu, Debian, RHEL, Rocky, Alma, Fedora) :

```bash
bash scripts/install-docker.sh      # Docker Engine + NVIDIA Container Toolkit, puis tests
exit                                # se reconnecter pour utiliser docker sans sudo
docker run --rm --gpus all ubuntu:24.04 nvidia-smi -L   # les conteneurs voient le GPU
```

Sur un serveur partagé, préviens l'admin du labo : le démon Docker modifie les règles réseau de la machine.
Sans sudo, il faut soit demander l'installation à l'admin, soit passer par la version sans Docker (plus bas).

Puis :

```bash
cd radar-vols-agent
cp .env.example .env                                   # puis remplir GIT_TOKEN (voir plus bas)
docker compose build agent
docker compose up -d vllm                              # 1er démarrage : téléchargement d'environ 30 Go
docker compose logs -f vllm                            # attendre « Application startup complete »
docker compose run --rm agent doctor                   # modèle, Google, sites d'aubaines, accès
docker compose run --rm agent run --quick              # essai : 2 pages Explorer et 2 villes
```

`doctor` affiche ✔ ou ✘ pour : le modèle (JSON et appels d'outils), Google Flights Explorer, la
vérification d'un vol, Google Hôtels, les trois sites d'aubaines, le data.json de la production,
le jeton GitHub et le SMTP s'ils sont fournis.

### Planifier

```bash
crontab -e     # coller le contenu de deploy/crontab.example (adapter le chemin)
```

ou, avec systemd (fuseau de Montréal géré directement) :

```bash
mkdir -p ~/.config/systemd/user && cp deploy/systemd/* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now radar-run.timer radar-compare.timer
loginctl enable-linger "$USER"    # pour que les minuteries tournent sans session ouverte
```

`scripts/run-daily.sh` démarre vLLM, lance l'agent (le modèle charge pendant le balayage d'Explorer),
puis arrête vLLM pour rendre le GPU aux autres utilisateurs du labo (`STOP_VLLM_AFTER_RUN=0` pour le garder).

### Jeton GitHub

GitHub → Settings → Developer settings → Fine-grained tokens → accès aux dépôts
`radar-vols-agent` (et, au moment de la bascule, `radar-vols-montreal`), permission **Contents : Read and write**.
Le jeton va dans `.env` (`GIT_TOKEN=`), qui n'est jamais publié. Les commits sont signés au nom d'Uriel.

## Commandes

| Commande | Rôle |
|---|---|
| `radar run [--mode shadow\|live] [--only flights\|hotels] [--quick] [--no-llm]` | exécution complète |
| `radar compare [--date AAAA-MM-JJ] [--recheck] [--push]` | rapport du mode ombre |
| `radar doctor` | diagnostic |
| `radar sync` | importe l'état publié par la production (avant la bascule) |

Avec Docker : `docker compose run --rm agent <commande>`. Chaque exécution laisse dans
`data/runs/AAAA-MM-JJ/` : `start.json`, `data.json`, `run.json` (candidats, nouveautés, expirations,
appels au modèle), `alert.txt` et les brouillons de courriels.

## Bascule en mode réel

1. Les rapports de `reports/` montrent un bon recouvrement plusieurs jours de suite.
2. `docker compose run --rm agent sync` (repart de l'état publié).
3. Dans `.env` : `RADAR_MODE=live`, `GIT_TOKEN` avec accès à `radar-vols-montreal`,
   `SMTP_USER` et `SMTP_PASSWORD` (mot de passe d'application Gmail).
4. Désactiver l'ancienne tâche planifiée. Les courriels partent séparément à Stella et à Uriel,
   seulement quand il y a de nouvelles aubaines.

## Dépannage

- **Google bloque le réseau de l'université** (`doctor` : 0 destination, page « trafic inhabituel ») :
  renseigner `BROWSER_PROXY` (par ex. un tunnel `ssh -D 1080` vers une machine hors campus puis
  `BROWSER_PROXY=socks5://127.0.0.1:1080`).
- **vLLM manque de mémoire** : baisser `VLLM_MAX_MODEL_LEN` (24576) ou `VLLM_GPU_UTIL` si le GPU est partagé.
  Sur une carte Ampere (RTX A6000), les poids FP8 passent par les noyaux Marlin (W8A16) ; sur Ada (L40S),
  le FP8 est natif.
- **Image `vllm/vllm-openai:qwen38` introuvable** : `VLLM_IMAGE=vllm/vllm-openai:latest` (vLLM ≥ 0.17).
- **Sans Docker** : `python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]" &&
  playwright install --with-deps chromium`, puis `vllm serve` avec les mêmes options que
  `docker-compose.yml` et `xvfb-run -a radar run`.

## Tests

```bash
pip install -e ".[dev]" && playwright install chromium
pytest -q
```

Les tests rejouent des sorties réelles de Google relevées le 8 décembre 2026 (`tests/fixtures/`)
et le data.json publié ce jour-là ; un faux navigateur et un faux modèle permettent de dérouler le
graphe complet sans GPU ni réseau.

## Licence

MIT. Le modèle Qwen3.8 est distribué sous licence Apache 2.0.
