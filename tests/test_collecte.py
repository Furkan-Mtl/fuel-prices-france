"""Tests de la mise en forme, du contrôle qualité, du fuseau horaire
et de l'écriture Parquet (sans appel à l'API)."""

from datetime import datetime, timezone

import pandas as pd
import pyarrow.parquet as pq
import pytest

from collecte import (
    SCHEMA_PARQUET,
    controler_qualite,
    enregistrer_parquet,
    heure_paris,
    mettre_en_forme,
)

DATE = datetime(2026, 10, 17, 9, 0)


def test_mettre_en_forme_une_ligne_par_carburant_vendu():
    stations = [{"id": 1, "ville": "Beauvais", "gazole_prix": 2.30, "sp95_prix": 2.20}]
    df = mettre_en_forme(stations, DATE)
    assert len(df) == 2  # la station ne vend que 2 carburants sur 6
    assert set(df["carburant"]) == {"gazole", "sp95"}
    assert (df["date_collecte"] == DATE).all()


def test_controler_qualite_retire_les_prix_invalides_et_aberrants():
    df = pd.DataFrame({
        "id": [1, 2, 3, 4],
        "carburant": ["gazole"] * 4,
        "prix": [2.0, 0.1, 5.0, "abc"],
    })
    propre = controler_qualite(df)
    assert list(propre["id"]) == [1]


def test_controler_qualite_retire_les_doublons():
    df = pd.DataFrame({"id": [1, 1], "carburant": ["gazole", "gazole"], "prix": [2.0, 2.0]})
    assert len(controler_qualite(df)) == 1


def test_controler_qualite_arrete_si_aucune_donnee():
    with pytest.raises(ValueError):
        controler_qualite(pd.DataFrame())


# --- Fuseau horaire ---------------------------------------------------------

def test_heure_paris_hiver():
    # GitHub Actions tourne en UTC : 7 h 23 UTC = 8 h 23 à Paris en hiver
    instant = datetime(2026, 1, 15, 7, 23, 45, 123456, tzinfo=timezone.utc)
    assert heure_paris(instant) == datetime(2026, 1, 15, 8, 23, 45)
    assert heure_paris(instant).tzinfo is None


def test_heure_paris_ete():
    instant = datetime(2026, 7, 15, 7, 23, tzinfo=timezone.utc)
    assert heure_paris(instant) == datetime(2026, 7, 15, 9, 23)


# --- Écriture Parquet -------------------------------------------------------

def _collecte_exemple() -> pd.DataFrame:
    stations = [
        {"id": 1000001, "adresse": "1 rue A", "cp": "01000", "ville": "Bourg",
         "departement": "Ain", "code_departement": "01", "region": "AURA",
         "code_region": "84", "latitude": "4620000", "longitude": "522000",
         "gazole_prix": 1.85, "gazole_maj": "2026-10-17T08:50:00+00:00",
         "e85_prix": 0.79, "e85_maj": None},
    ]
    return controler_qualite(mettre_en_forme(stations, DATE))


def test_enregistrer_parquet_chemin_et_types(tmp_path):
    df = _collecte_exemple()
    fichier = enregistrer_parquet(df, tmp_path, DATE)

    assert fichier == tmp_path / "2026" / "10" / "prix_2026-10-17_09h00.parquet"
    table = pq.read_table(fichier)
    assert table.schema.equals(SCHEMA_PARQUET)

    relu = table.to_pandas()
    assert len(relu) == len(df) == 2
    assert (relu["cp"] == "01000").all()          # zéro de tête conservé
    assert (relu["code_departement"] == "01").all()


def test_enregistrer_parquet_dates_en_heure_de_paris(tmp_path):
    relu = pd.read_parquet(enregistrer_parquet(_collecte_exemple(), tmp_path, DATE))
    paris = pd.Timestamp("2026-10-17 09:00", tz="Europe/Paris")
    assert (relu["date_collecte"] == paris).all()
    assert str(relu["date_collecte"].dt.tz) == "Europe/Paris"

    # L'API écrit l'heure de Paris suivie d'un « +00:00 » erroné :
    # 08:50 doit rester 08:50 à Paris, et non devenir 10:50.
    gazole = relu.loc[relu["carburant"] == "gazole", "date_maj_prix"].iloc[0]
    assert gazole == pd.Timestamp("2026-10-17 08:50", tz="Europe/Paris")
    assert relu.loc[relu["carburant"] == "e85", "date_maj_prix"].isna().all()
