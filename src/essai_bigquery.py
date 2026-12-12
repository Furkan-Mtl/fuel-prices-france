"""
Test de faisabilité de BigQuery en mode bac à sable (sans facturation).

1. crée le dataset « carburants » (région EU) s'il n'existe pas ;
2. charge tous les fichiers de data/parquet/ dans la table « prix_brut » par
   des load jobs (pas de DML) : WRITE_TRUNCATE pour le premier fichier,
   WRITE_APPEND pour les suivants ;
3. vérifie que le nombre de lignes de BigQuery est égal à celui des fichiers ;
4. affiche la date d'expiration de la table (60 jours dans le bac à sable),
   avant et après le rechargement ;
5. calcule le prix médian par carburant à la dernière collecte, et le compare
   au même calcul fait avec pandas sur le dernier fichier local.

Clé : le seul fichier .json de ~/.gcp/ (ou la variable
GOOGLE_APPLICATION_CREDENTIALS). Seul son chemin est utilisé ; son contenu
n'est jamais affiché.

Utilisation :
    pip install -r requirements-cloud.txt
    python src/essai_bigquery.py                    # rechargement par WRITE_TRUNCATE
    python src/essai_bigquery.py --mode supprimer   # suppression de la table, puis chargement
"""

import argparse
import os
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
from google.api_core.exceptions import GoogleAPICallError
from google.auth.exceptions import GoogleAuthError
from google.cloud import bigquery
from google.oauth2 import service_account

import collecte

PROJET = "prix-carburants-517423"
DATASET = f"{PROJET}.carburants"
TABLE = f"{DATASET}.prix_brut"
REGION = "EU"

REQUETE_MEDIANE = f"""
SELECT carburant, COUNT(*) AS nb_prix, ANY_VALUE(mediane) AS prix_median,
       FORMAT_TIMESTAMP('%d/%m/%Y %H:%M', ANY_VALUE(date_collecte), 'Europe/Paris') AS collecte
FROM (
  SELECT carburant, prix, date_collecte,
         PERCENTILE_CONT(prix, 0.5) OVER (PARTITION BY carburant) AS mediane
  FROM `{TABLE}`
  WHERE date_collecte = (SELECT MAX(date_collecte) FROM `{TABLE}`)
)
GROUP BY carburant
ORDER BY carburant
"""


class EchecEtape(Exception):
    """Une étape a échoué : le script s'arrête sans rien contourner."""


@contextmanager
def etape(nom: str):
    """Affiche le nom de l'étape et transforme les erreurs Google en arrêt clair."""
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
    return f"{instant.astimezone(collecte.FUSEAU_PARIS):%d/%m/%Y %H:%M:%S} (Paris)"


def lire_expiration(client: bigquery.Client) -> tuple[datetime, datetime] | None:
    """(created, expires) de la table, ou None si elle n'existe pas."""
    tables = {t.table_id for t in client.list_tables(DATASET)}
    if "prix_brut" not in tables:
        return None
    table = client.get_table(TABLE)
    return table.created, table.expires


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--mode", choices=["truncate", "supprimer"], default="truncate")
    mode = parser.parse_args().mode

    fichiers = sorted(collecte.DOSSIER_PARQUET.rglob("prix_*.parquet"))
    if not fichiers:
        raise SystemExit(f"Aucun fichier Parquet dans {collecte.DOSSIER_PARQUET}")
    lignes_fichiers = sum(pq.ParquetFile(f).metadata.num_rows for f in fichiers)
    print(f"Mode : {mode} | fichiers : {len(fichiers)} | lignes dans les fichiers : {lignes_fichiers}")

    credentials = service_account.Credentials.from_service_account_file(chemin_cle())
    client = bigquery.Client(project=PROJET, credentials=credentials, location=REGION)

    with etape("1. Dataset"):
        existe = any(d.dataset_id == "carburants" for d in client.list_datasets())
        objet = bigquery.Dataset(DATASET)
        objet.location = REGION
        dataset = client.create_dataset(objet, exists_ok=True)
        print(f"  Dataset {DATASET} : {'existait déjà' if existe else 'créé'}, région {dataset.location}")
        expiration_ms = dataset.default_table_expiration_ms
        jours = f"{expiration_ms / 86_400_000:.0f} jours" if expiration_ms else "aucune"
        print(f"  Expiration par défaut des tables : {jours}")

    with etape("Expiration avant le rechargement"):
        avant = lire_expiration(client)
        if avant is None:
            print("  La table prix_brut n'existe pas encore.")
        else:
            print(f"  created : {heure_paris(avant[0])} | expires : {heure_paris(avant[1])}")

    with etape("2. Chargement (load jobs)"):
        if mode == "supprimer":
            client.delete_table(TABLE, not_found_ok=True)
            print("  Table prix_brut supprimée avant le chargement.")
        lignes_jobs = 0
        for numero, fichier in enumerate(fichiers, start=1):
            config = bigquery.LoadJobConfig(
                source_format=bigquery.SourceFormat.PARQUET,
                write_disposition=(bigquery.WriteDisposition.WRITE_TRUNCATE if numero == 1
                                   else bigquery.WriteDisposition.WRITE_APPEND),
            )
            with open(fichier, "rb") as flux:
                job = client.load_table_from_file(flux, TABLE, job_config=config)
            job.result()
            lignes_jobs += job.output_rows
            print(f"  {numero:>2}/{len(fichiers)} {fichier.name} : {job.output_rows} lignes")
        table = client.get_table(TABLE)
        print("  Schéma : " + ", ".join(f"{c.name} {c.field_type}" for c in table.schema))

    with etape("3. Contrôle du nombre de lignes"):
        print(f"  Fichiers Parquet : {lignes_fichiers}")
        print(f"  Load jobs        : {lignes_jobs}")
        print(f"  Table BigQuery   : {table.num_rows}")
        if not lignes_fichiers == lignes_jobs == table.num_rows:
            print("ÉCHEC : les trois totaux ne sont pas égaux.")
            sys.exit(1)
        print("  OK : les trois totaux sont égaux.")

    with etape("4. Expiration de la table"):
        print(f"  created : {heure_paris(table.created)}")
        print(f"  expires : {heure_paris(table.expires)}")
        if table.expires is None:
            print("  ATTENTION : aucune expiration. Le projet n'est peut-être pas en bac à sable.")
        else:
            duree = table.expires - table.created
            print(f"  Durée de vie : {duree.total_seconds() / 86_400:.2f} jours")
        if avant is not None:
            ecart = (table.expires - avant[1]) if (table.expires and avant[1]) else None
            if ecart is None:
                print("  Comparaison impossible : une des deux expirations est vide.")
            elif ecart.total_seconds() == 0:
                print(f"  Avant/après ({mode}) : expiration inchangée.")
            else:
                print(f"  Avant/après ({mode}) : expiration repoussée de {ecart}.")
            print(f"  created avant : {heure_paris(avant[0])} | après : {heure_paris(table.created)}")

    with etape("5. Prix médian par carburant à la dernière collecte"):
        job = client.query(REQUETE_MEDIANE)
        resultat = pd.DataFrame([dict(ligne) for ligne in job.result()])
        print(f"  Octets lus : {job.total_bytes_processed:,}".replace(",", " "))

        # Les noms (prix_AAAA-MM-JJ_HHhMM) suivent l'ordre chronologique
        dernier = pd.read_parquet(max(fichiers, key=lambda f: f.name))
        locale = dernier.groupby("carburant")["prix"].median().rename("mediane_pandas")
        comparaison = resultat.set_index("carburant").join(locale)
        comparaison["identique"] = (comparaison["prix_median"] - comparaison["mediane_pandas"]).abs() < 1e-9
        print(comparaison.to_string())
        if not comparaison["identique"].all():
            print("ÉCHEC : BigQuery et pandas ne donnent pas la même médiane.")
            sys.exit(1)
        print("  OK : médianes identiques à pandas.")


if __name__ == "__main__":
    try:
        main()
    except EchecEtape:
        sys.exit(1)
