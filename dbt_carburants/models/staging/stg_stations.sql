-- Stations nettoyées : textes sans espaces superflus, région absente explicite
with source as (
{% if target.type == 'bigquery' %}
    -- prix_brut répète les colonnes de la station sur chaque ligne :
    -- on garde celles de sa dernière collecte (même règle que chargement.py)
    select
        id as id_station, adresse, cp as code_postal, ville, departement,
        code_departement, region, latitude, longitude
    from (
        select
            *,
            row_number() over (partition by id order by date_collecte desc, carburant) as rang
        from {{ source('brut_bq', 'prix_brut') }}
    )
    where rang = 1
{% else %}
    select
        id_station, adresse, code_postal, ville, departement,
        code_departement, region, latitude, longitude
    from {{ source('brut', 'stations') }}
{% endif %}
)

select
    id_station,
    trim(adresse)                         as adresse,
    code_postal,
    {{ initcap_texte('trim(ville)') }}    as ville,
    departement,
    code_departement,
    nullif(trim(region), '')              as region,
    latitude,
    longitude
from source
