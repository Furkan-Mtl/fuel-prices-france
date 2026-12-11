"""
Collecte des prix des carburants en France.

Source : API officielle data.economie.gouv.fr
Jeu de données : « Prix des carburants en France - Flux instantané - v2 »
(mis à jour toutes les 10 minutes).

Le script télécharge toutes les stations, transforme les données au format
« une ligne = une station x un carburant », contrôle leur qualité, puis les
enregistre dans data/raw/ sous forme de fichier CSV daté, et dans
data/parquet/AAAA/MM/ au format Parquet (copie archivée par GitHub Actions
sur la branche « donnees »).

La date de collecte est toujours l'heure de Paris, quel que soit le fuseau
de la machine (GitHub Actions et Docker tournent en UTC).

Utilisation (depuis le dossier du projet, avec le .venv activé) :
    python src/collecte.py
"""

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import requests

URL_EXPORT = (
    "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/"
    "prix-des-carburants-en-france-flux-instantane-v2/exports/json"
)

CARBURANTS = ["gazole", "sp95", "sp98", "e10", "e85", "gplc"]

COLONNES_STATION = [
    "id", "adresse", "cp", "ville",
    "departement", "code_departement", "region", "code_region",
    "latitude", "longitude",
]

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_SORTIE = RACINE / "data" / "raw"
DOSSIER_PARQUET = RACINE / "data" / "parquet"

FUSEAU_PARIS = ZoneInfo("Europe/Paris")

# Colonnes de code à garder en texte : "01000" ne doit pas devenir 1000
COLONNES_TEXTE = [
    "adresse", "cp", "ville", "departement", "code_departement",
    "region", "code_region", "carburant",
]

# Schéma figé : tous les fichiers Parquet ont exactement les mêmes types,
# ce qu'exige BigQuery pour lire un dossier de fichiers comme une seule table.
SCHEMA_PARQUET = pa.schema([
    ("id", pa.int64()),
    ("adresse", pa.string()),
    ("cp", pa.string()),
    ("ville", pa.string()),
    ("departement", pa.string()),
    ("code_departement", pa.string()),
    ("region", pa.string()),
    ("code_region", pa.string()),
    ("latitude", pa.float64()),
    ("longitude", pa.float64()),
    ("carburant", pa.string()),
    ("prix", pa.float64()),
    ("date_maj_prix", pa.timestamp("us", tz="Europe/Paris")),
    ("date_collecte", pa.timestamp("us", tz="Europe/Paris")),
])


def heure_paris(instant: datetime | None = None) -> datetime:
    """
    Renvoie l'heure de Paris (sans fuseau attaché, à la seconde près).
    `instant` doit porter un fuseau ; par défaut, c'est l'instant présent.
    Le résultat ne dépend pas du fuseau de la machine.
    """
    if instant is None:
        instant = datetime.now(timezone.utc)
    return instant.astimezone(FUSEAU_PARIS).replace(microsecond=0, tzinfo=None)


def nom_fichier(date_collecte: datetime) -> str:
    """Nom commun aux fichiers CSV et Parquet, sans extension."""
    return f"prix_{date_collecte:%Y-%m-%d_%Hh%M}"


def telecharger_stations() -> list[dict]:
    """Télécharge toutes les stations en un seul appel à l'API."""
    reponse = requests.get(URL_EXPORT, timeout=120)
    reponse.raise_for_status()
    return reponse.json()


def mettre_en_forme(stations: list[dict], date_collecte: datetime) -> pd.DataFrame:
    """
    Passe d'un format « large » (une colonne de prix par carburant)
    à un format « long » : une ligne par station et par carburant.
    Ce format est bien plus simple à analyser en SQL et dans Power BI.
    """
    lignes = []
    for station in stations:
        for carburant in CARBURANTS:
            prix = station.get(f"{carburant}_prix")
            if prix is None:
                # La station ne vend pas ce carburant : on ne crée pas de ligne.
                continue
            ligne = {colonne: station.get(colonne) for colonne in COLONNES_STATION}
            ligne["carburant"] = carburant
            ligne["prix"] = prix
            ligne["date_maj_prix"] = station.get(f"{carburant}_maj")
            ligne["date_collecte"] = date_collecte
            lignes.append(ligne)
    return pd.DataFrame(lignes)


def controler_qualite(df: pd.DataFrame) -> pd.DataFrame:
    """
    Contrôle la qualité des données et renvoie une copie nettoyée :
    - arrêt si aucune donnée n'a été récupérée ;
    - suppression des prix non numériques ou hors de [0,50 € ; 4 €] ;
    - suppression des doublons station / carburant.
    """
    if df.empty:
        raise ValueError("Aucune donnée récupérée : l'API a peut-être changé.")

    df = df.copy()
    df["prix"] = pd.to_numeric(df["prix"], errors="coerce")
    invalides = df["prix"].isna()
    aberrants = (df["prix"] < 0.5) | (df["prix"] > 4)
    doublons = df.duplicated(subset=["id", "carburant"])

    print(f"  Prix non numériques       : {invalides.sum()}")
    print(f"  Prix hors [0,50 € ; 4 €]  : {aberrants.sum()}")
    print(f"  Doublons station/carburant: {doublons.sum()}")

    propre = df[~invalides & ~aberrants].drop_duplicates(subset=["id", "carburant"])
    print(f"  Lignes conservées         : {len(propre)} / {len(df)}")
    return propre


def vers_heure_paris(dates: pd.Series) -> pd.Series:
    """
    Convertit des dates en heure de Paris, avec fuseau.

    L'API renvoie l'heure de Paris suivie d'un décalage « +00:00 » erroné
    (vérifié sur l'historique : lu comme de l'UTC, des prix seraient mis à
    jour après la collecte). On retire donc le décalage sans convertir,
    puis on rattache le fuseau Europe/Paris. Lors du passage à l'heure
    d'hiver, l'heure en double est prise en heure d'hiver.
    """
    texte = dates.astype("string").str.replace(r"(Z|[+-]\d{2}:?\d{2})$", "", regex=True)
    naives = pd.to_datetime(texte, errors="coerce", format="ISO8601")
    return naives.dt.tz_localize(FUSEAU_PARIS, ambiguous=False, nonexistent="shift_forward")


def enregistrer_parquet(df: pd.DataFrame, dossier_racine: Path,
                        date_collecte: datetime) -> Path:
    """
    Enregistre la collecte en Parquet dans dossier_racine/AAAA/MM/
    avec le schéma SCHEMA_PARQUET, et renvoie le chemin du fichier.
    `date_collecte` est l'heure de Paris, sans fuseau.
    """
    table = df[SCHEMA_PARQUET.names].copy()
    table["id"] = pd.to_numeric(table["id"]).astype("int64")
    for colonne in COLONNES_TEXTE:
        table[colonne] = table[colonne].astype("string")
    for colonne in ["latitude", "longitude", "prix"]:
        table[colonne] = pd.to_numeric(table[colonne], errors="coerce").astype("float64")
    table["date_maj_prix"] = vers_heure_paris(table["date_maj_prix"])
    table["date_collecte"] = (
        pd.to_datetime(table["date_collecte"]).dt.tz_localize(FUSEAU_PARIS)
    )

    dossier = dossier_racine / f"{date_collecte:%Y}" / f"{date_collecte:%m}"
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / f"{nom_fichier(date_collecte)}.parquet"
    pq.write_table(
        pa.Table.from_pandas(table, schema=SCHEMA_PARQUET, preserve_index=False),
        fichier,
        compression="zstd",
    )
    return fichier


def main() -> None:
    date_collecte = heure_paris()
    print(f"Collecte du {date_collecte:%d/%m/%Y à %H:%M} (heure de Paris)")

    stations = telecharger_stations()
    if not stations:
        raise RuntimeError("L'API n'a renvoyé aucune station : collecte annulée.")
    print(f"  Stations téléchargées     : {len(stations)}")

    df = mettre_en_forme(stations, date_collecte)
    print(f"  Lignes station x carburant: {len(df)}")

    df = controler_qualite(df)

    DOSSIER_SORTIE.mkdir(parents=True, exist_ok=True)
    fichier = DOSSIER_SORTIE / f"{nom_fichier(date_collecte)}.csv"
    df.to_csv(fichier, index=False, encoding="utf-8")
    print(f"  Fichier CSV enregistré    : {fichier}")

    fichier_parquet = enregistrer_parquet(df, DOSSIER_PARQUET, date_collecte)
    print(f"  Fichier Parquet enregistré: {fichier_parquet}")


if __name__ == "__main__":
    main()
