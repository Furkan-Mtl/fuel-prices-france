r"""
Conversion ponctuelle de l'historique : data/raw/prix_*.csv -> Parquet.

Chaque CSV devient data/parquet/AAAA/MM/prix_AAAA-MM-JJ_HHhMM.parquet, avec
le même schéma et le même nommage que la collecte quotidienne
(collecte.enregistrer_parquet). Le script ne fait aucune opération git et
peut être relancé : il réécrit simplement les mêmes fichiers.

Hypothèse : les CSV ont été collectés sur un PC à l'heure de Paris, donc
leur date_collecte est déjà l'heure de Paris.

Mise en route, dans cet ordre :
  1. pousser les commits sur main ;
  2. lancer ce script, puis publier l'historique sur la branche orpheline
     « donnees » (PowerShell, depuis le dossier du projet) :

        python src/convertir_historique.py
        git ls-remote --exit-code --heads origin donnees   # code 2 attendu : branche absente
        git worktree add --orphan -b donnees ..\fuel-donnees
        New-Item -ItemType Directory -Force ..\fuel-donnees\donnees
        Copy-Item -Recurse data\parquet\* ..\fuel-donnees\donnees\
        git -C ..\fuel-donnees add donnees
        git -C ..\fuel-donnees commit -m "ajout de l'historique des collectes"
        git -C ..\fuel-donnees push -u origin donnees
        git worktree remove ..\fuel-donnees

  3. seulement ensuite, lancer une première fois le workflow à la main
     (GitHub > Actions > Collecte quotidienne > Run workflow).

Utilisation :
    python src/convertir_historique.py
"""

import pandas as pd

import collecte


def main() -> None:
    fichiers = sorted(collecte.DOSSIER_SORTIE.glob("prix_*.csv"))
    if not fichiers:
        raise FileNotFoundError(f"Aucun fichier dans {collecte.DOSSIER_SORTIE}")

    total = 0
    for fichier in fichiers:
        df = pd.read_csv(fichier, dtype={c: str for c in collecte.COLONNES_TEXTE})
        dates = pd.to_datetime(df["date_collecte"]).unique()
        if len(dates) != 1:
            raise ValueError(f"{fichier.name} : plusieurs dates de collecte ({len(dates)})")
        date_collecte = pd.Timestamp(dates[0]).to_pydatetime()

        sortie = collecte.enregistrer_parquet(df, collecte.DOSSIER_PARQUET, date_collecte)
        if sortie.stem != fichier.stem:
            print(f"  Attention : {fichier.name} -> {sortie.name} (date du fichier différente)")
        total += len(df)
        print(f"  {fichier.name} -> {sortie.relative_to(collecte.RACINE)} ({len(df)} lignes)")

    print(f"Fichiers convertis : {len(fichiers)}, lignes : {total}")


if __name__ == "__main__":
    main()
