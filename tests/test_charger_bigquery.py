"""Tests de la partie sans BigQuery de charger_bigquery (ni réseau ni clé)."""

import sys
from datetime import datetime

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from charger_bigquery import (
    compter_lignes,
    fusionner_parquet,
    lister_fichiers,
    regrouper_en_paquets,
)
from collecte import SCHEMA_PARQUET, enregistrer_parquet


def _collecte(nb_stations: int) -> pd.DataFrame:
    """Une collecte factice : une ligne de gazole par station."""
    return pd.DataFrame({
        "id": range(1, nb_stations + 1),
        "adresse": "1 rue A", "cp": "01000", "ville": "Bourg",
        "departement": "Ain", "code_departement": "01",
        "region": "Auvergne-Rhône-Alpes", "code_region": "84",
        "latitude": 4620000.0, "longitude": 522000.0,
        "carburant": "gazole", "prix": 1.85,
        "date_maj_prix": "2026-10-17T08:50:00+00:00",
        "date_collecte": datetime(2026, 1, 1),
    })


@pytest.fixture
def dossier(tmp_path):
    """Trois collectes sur deux mois, écrites comme par la collecte quotidienne."""
    for date, nb in [(datetime(2026, 11, 30, 9, 0), 3),
                     (datetime(2026, 10, 12, 19, 25), 2),
                     (datetime(2026, 12, 1, 9, 0), 4)]:
        df = _collecte(nb).assign(date_collecte=date)
        enregistrer_parquet(df, tmp_path, date)
    return tmp_path


# --- Lecture des fichiers ---------------------------------------------------

def test_lister_fichiers_trie_et_ignore_les_autres(dossier):
    (dossier / "2026" / "12" / "notes.txt").write_text("à ignorer")
    pq.write_table(pa.table({"x": [1]}), dossier / "2026" / "12" / "autre.parquet")

    fichiers = lister_fichiers(dossier)
    assert [f.name for f in fichiers] == [
        "prix_2026-10-12_19h25.parquet",
        "prix_2026-11-30_09h00.parquet",
        "prix_2026-12-01_09h00.parquet",
    ]


def test_lister_fichiers_dossier_vide(tmp_path):
    with pytest.raises(FileNotFoundError):
        lister_fichiers(tmp_path)


def test_compter_lignes(dossier):
    assert compter_lignes(lister_fichiers(dossier)) == 2 + 3 + 4


# --- Regroupement en paquets ------------------------------------------------

def test_regrouper_sans_limite_un_seul_paquet(dossier):
    fichiers = lister_fichiers(dossier)
    assert regrouper_en_paquets(fichiers) == [fichiers]


def test_regrouper_avec_limite_garde_ordre_et_tous_les_fichiers(dossier):
    fichiers = lister_fichiers(dossier)
    taille = max(f.stat().st_size for f in fichiers)
    paquets = regrouper_en_paquets(fichiers, taille_max_octets=taille * 2)

    assert len(paquets) == 2
    assert [f for paquet in paquets for f in paquet] == fichiers  # ni perte ni doublon


def test_regrouper_fichier_trop_gros_seul_dans_son_paquet(dossier):
    fichiers = lister_fichiers(dossier)
    paquets = regrouper_en_paquets(fichiers, taille_max_octets=1)
    assert paquets == [[f] for f in fichiers]


# --- Fusion -----------------------------------------------------------------

def test_fusionner_parquet_garde_lignes_et_schema(dossier, tmp_path_factory):
    fichiers = lister_fichiers(dossier)
    sortie = tmp_path_factory.mktemp("fusion") / "fusion.parquet"

    assert fusionner_parquet(fichiers, sortie) == compter_lignes(fichiers)
    assert compter_lignes([sortie]) == 9
    table = pq.read_table(sortie)
    assert table.schema.equals(SCHEMA_PARQUET)
    assert set(table.column("cp").to_pylist()) == {"01000"}


def test_fusionner_parquet_refuse_un_schema_different(dossier, tmp_path_factory):
    fichiers = lister_fichiers(dossier)
    intrus = dossier / "2026" / "12" / "prix_2026-12-31_09h00.parquet"
    pq.write_table(pa.table({"id": [1], "prix": [1.5]}), intrus)

    with pytest.raises(ValueError, match="prix_2026-12-31_09h00"):
        fusionner_parquet(fichiers + [intrus], tmp_path_factory.mktemp("f") / "f.parquet")


def test_module_importable_sans_bigquery():
    # La CI de tests n'installe pas google-cloud-bigquery
    assert "google.cloud.bigquery" not in sys.modules
