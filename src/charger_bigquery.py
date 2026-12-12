"""
Chargement quotidien des fichiers Parquet dans BigQuery (bac à sable, sans
facturation) : table prix-carburants-517423.carburants.prix_brut.

Règles :
- load jobs et copy jobs uniquement, jamais de DML ;
- pas de partitionnement par date (dans le bac à sable, les partitions
  expirent aussi au bout de 60 jours) ;
- prix_brut n'est supprimée qu'après chargement et vérification d'une table
  temporaire, prix_brut_nouveau. Recréer prix_brut chaque jour repousse son
  expiration de 60 jours (WRITE_TRUNCATE ne la repousse pas).

Déroulé :
1. fusion de tous les fichiers Parquet du dossier en un seul fichier local
   (un load job ne prend qu'un fichier local ; plusieurs fichiers en un seul
   job exigent Cloud Storage, donc la facturation) ;
2. chargement dans prix_brut_nouveau, recréée à chaque fois ;
3. contrôle : nombre de lignes = somme des lignes des fichiers, sinon arrêt
   sans toucher à prix_brut ;
4. suppression de prix_brut, puis recréation par copie de prix_brut_nouveau ;
5. contrôle du nombre de lignes et de la nouvelle date d'expiration ;
6. suppression de prix_brut_nouveau.

Clé : GOOGLE_APPLICATION_CREDENTIALS (définie par google-github-actions/auth
dans GitHub Actions), sinon le seul fichier .json de ~/.gcp. Seul son chemin
est utilisé.

Utilisation :
    pip install -r requirements-cloud.txt
    python src/charger_bigquery.py data/parquet
    python src/charger_bigquery.py data/parquet --taille-paquet-mo 100   # par paquets
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow.parquet as pq

PROJET = "prix-carburants-517423"
DATASET = f"{PROJET}.carburants"
TABLE = f"{DATASET}.prix_brut"
TABLE_TEMPORAIRE = f"{DATASET}.prix_brut_nouveau"
REGION = "EU"

FUSEAU_PARIS = ZoneInfo("Europe/Paris")
DUREE_BAC_A_SABLE = timedelta(days=60)


# --- Partie sans BigQuery (testée par pytest) ---------------------------------

def lister_fichiers(dossier: Path) -> list[Path]:
    """Fichiers prix_*.parquet de toute l'arborescence, par ordre chronologique."""
    fichiers = sorted(Path(dossier).rglob("prix_*.parquet"), key=lambda f: f.name)
    if not fichiers:
        raise FileNotFoundError(f"Aucun fichier prix_*.parquet dans {dossier}")
    return fichiers


def compter_lignes(fichiers: list[Path]) -> int:
    """Somme des lignes, lue dans les métadonnées Parquet (sans lire les données)."""
    return sum(pq.ParquetFile(f).metadata.num_rows for f in fichiers)


def regrouper_en_paquets(fichiers: list[Path],
                         taille_max_octets: int | None = None) -> list[list[Path]]:
    """
    Regroupe les fichiers en paquets, dans l'ordre. Sans limite : un seul
    paquet. Avec une limite : nouveau paquet dès que la taille cumulée la
    dépasserait ; un fichier plus gros que la limite forme un paquet seul.
    """
    if taille_max_octets is None:
        return [list(fichiers)] if fichiers else []
    paquets: list[list[Path]] = []
    paquet: list[Path] = []
    taille = 0
    for fichier in fichiers:
        poids = fichier.stat().st_size
        if paquet and taille + poids > taille_max_octets:
            paquets.append(paquet)
            paquet, taille = [], 0
        paquet.append(fichier)
        taille += poids
    if paquet:
        paquets.append(paquet)
    return paquets


def fusionner_parquet(fichiers: list[Path], sortie: Path) -> int:
    """
    Écrit tous les fichiers dans un seul Parquet, fichier par fichier
    (mémoire limitée à un fichier à la fois). Tous doivent avoir le même
    schéma. Renvoie le nombre de lignes écrites.
    """
    schema = pq.read_schema(fichiers[0])
    lignes = 0
    with pq.ParquetWriter(sortie, schema, compression="zstd") as ecrivain:
        for fichier in fichiers:
            table = pq.read_table(fichier)
            if not table.schema.equals(schema):
                raise ValueError(f"Schéma différent dans {fichier.name} : fusion impossible")
            ecrivain.write_table(table)
            lignes += table.num_rows
    return lignes


# --- Partie BigQuery ----------------------------------------------------------

class EchecEtape(Exception):
    """Une étape a échoué : le script s'arrête sans rien contourner."""


@contextmanager
def etape(nom: str):
    """Affiche le nom de l'étape et transforme les erreurs Google en arrêt clair."""
    from google.api_core.exceptions import GoogleAPICallError
    from google.auth.exceptions import GoogleAuthError

    print(f"\n=== {nom}")
    try:
        yield
    except (GoogleAPICallError, GoogleAuthError) as erreur:
        code = getattr(erreur, "code", None)
        message = getattr(erreur, "message", None) or str(erreur)
        print(f"ÉCHEC à l'étape « {nom} » (code {code}) : {message}")
        texte = message.lower()
        if "billing" in texte or "sandbox" in texte:
            print("-> L'erreur évoque la facturation ou le bac à sable : "
                  "c'est probablement une limite du mode sans facturation.")
        elif code == 403:
            print("-> Erreur de permissions : il manque sans doute un rôle au "
                  "compte de service (Utilisateur BigQuery, Éditeur de données BigQuery).")
        raise EchecEtape(nom) from erreur


def arreter(message: str) -> None:
    print(f"ÉCHEC : {message}")
    raise EchecEtape(message)


def chemin_cle() -> Path:
    """Chemin de la clé : GOOGLE_APPLICATION_CREDENTIALS, sinon le seul .json de ~/.gcp."""
    variable = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if variable:
        print("  Clé : chemin lu dans GOOGLE_APPLICATION_CREDENTIALS")
        return Path(variable)
    cles = list((Path.home() / ".gcp").glob("*.json"))
    if len(cles) != 1:
        raise SystemExit(f"Il faut exactement un fichier .json dans ~/.gcp ({len(cles)} trouvé(s)).")
    print("  Clé : trouvée dans ~/.gcp")
    return cles[0]


def heure_paris(instant: datetime | None) -> str:
    if instant is None:
        return "aucune"
    return f"{instant.astimezone(FUSEAU_PARIS):%d/%m/%Y %H:%M:%S} (Paris)"


def table_existante(client, table_id: str):
    """La table si elle existe, sinon None."""
    from google.api_core.exceptions import NotFound
    try:
        return client.get_table(table_id)
    except NotFound:
        return None


def charger(dossier: Path, taille_paquet_mo: float | None) -> None:
    from google.cloud import bigquery
    from google.oauth2 import service_account

    with etape("1. Fichiers Parquet"):
        fichiers = lister_fichiers(dossier)
        total = compter_lignes(fichiers)
        limite = int(taille_paquet_mo * 1024 * 1024) if taille_paquet_mo else None
        paquets = regrouper_en_paquets(fichiers, limite)
        print(f"  {len(fichiers)} fichiers, {total} lignes, "
              f"{len(paquets)} paquet(s) donc {len(paquets)} load job(s)")

    credentials = service_account.Credentials.from_service_account_file(chemin_cle())
    client = bigquery.Client(project=PROJET, credentials=credentials, location=REGION)

    with tempfile.TemporaryDirectory() as dossier_temporaire:
        with etape("2. Chargement de la table temporaire prix_brut_nouveau"):
            client.delete_table(TABLE_TEMPORAIRE, not_found_ok=True)
            lignes_jobs = 0
            for numero, paquet in enumerate(paquets, start=1):
                fusion = Path(dossier_temporaire) / f"paquet_{numero}.parquet"
                lignes_fusion = fusionner_parquet(paquet, fusion)
                if lignes_fusion != compter_lignes(paquet):
                    arreter(f"la fusion du paquet {numero} a perdu des lignes")
                config = bigquery.LoadJobConfig(
                    source_format=bigquery.SourceFormat.PARQUET,
                    write_disposition=(bigquery.WriteDisposition.WRITE_TRUNCATE if numero == 1
                                       else bigquery.WriteDisposition.WRITE_APPEND),
                )
                with open(fusion, "rb") as flux:
                    job = client.load_table_from_file(flux, TABLE_TEMPORAIRE, job_config=config)
                job.result()
                lignes_jobs += job.output_rows
                taille_mo = fusion.stat().st_size / 1024 / 1024
                print(f"  Paquet {numero}/{len(paquets)} : {len(paquet)} fichiers, "
                      f"{taille_mo:.1f} Mo, {job.output_rows} lignes chargées")

    with etape("3. Contrôle de la table temporaire"):
        temporaire = client.get_table(TABLE_TEMPORAIRE)
        print(f"  Fichiers : {total} | load jobs : {lignes_jobs} | prix_brut_nouveau : {temporaire.num_rows}")
        if not total == lignes_jobs == temporaire.num_rows:
            arreter("nombre de lignes différent : prix_brut n'est pas modifiée, "
                    "prix_brut_nouveau est conservée pour analyse.")
        print("  OK : prix_brut peut être remplacée.")

    with etape("4. Remplacement de prix_brut par copie de la table temporaire"):
        ancienne = table_existante(client, TABLE)
        ancienne_expiration = ancienne.expires if ancienne else None
        print(f"  Ancienne expiration : {heure_paris(ancienne_expiration)}")
        client.delete_table(TABLE, not_found_ok=True)
        print("  prix_brut supprimée.")
        try:
            client.copy_table(TABLE_TEMPORAIRE, TABLE).result()
        except Exception:
            print("  La copie a échoué : prix_brut est absente, mais prix_brut_nouveau "
                  "(vérifiée) est conservée. La prochaine exécution recrée tout.")
            raise
        print("  prix_brut recréée par copie.")

    with etape("5. Contrôle de prix_brut"):
        table = client.get_table(TABLE)
        print(f"  Lignes : {table.num_rows} (attendu : {total})")
        print(f"  created : {heure_paris(table.created)} | expires : {heure_paris(table.expires)}")
        if table.num_rows != total:
            arreter("nombre de lignes de prix_brut différent ; prix_brut_nouveau est conservée.")
        if table.expires is None:
            arreter("prix_brut n'a pas de date d'expiration : le projet n'est peut-être "
                    "plus en bac à sable.")
        if abs((table.expires - table.created) - DUREE_BAC_A_SABLE) > timedelta(minutes=5):
            arreter(f"durée de vie inattendue : {table.expires - table.created}")
        if ancienne_expiration and table.expires <= ancienne_expiration:
            arreter("l'expiration n'a pas été repoussée : l'historique risque d'expirer.")
        if ancienne_expiration:
            print(f"  OK : expiration repoussée de {table.expires - ancienne_expiration}.")
        else:
            print("  OK : première création de prix_brut.")

    with etape("6. Suppression de la table temporaire"):
        client.delete_table(TABLE_TEMPORAIRE)
        print("  prix_brut_nouveau supprimée.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chargement des fichiers Parquet dans BigQuery.")
    parser.add_argument("dossier", type=Path, help="dossier contenant les fichiers prix_*.parquet")
    parser.add_argument("--taille-paquet-mo", type=float, default=None,
                        help="charge par paquets de cette taille (par défaut : un seul chargement)")
    arguments = parser.parse_args()
    try:
        charger(arguments.dossier, arguments.taille_paquet_mo)
    except EchecEtape:
        sys.exit(1)
    print("\nChargement terminé.")


if __name__ == "__main__":
    main()
