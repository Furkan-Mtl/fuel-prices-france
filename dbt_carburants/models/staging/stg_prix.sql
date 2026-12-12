-- Prix typés, avec l'âge du prix au moment de la collecte
with source as (
{% if target.type == 'bigquery' %}
    select id as id_station, carburant, prix, date_maj_prix, date_collecte
    from {{ source('brut_bq', 'prix_brut') }}
{% else %}
    select id_station, carburant, prix, date_maj_prix, date_collecte
    from {{ source('brut', 'prix') }}
{% endif %}
)

select
    id_station,
    lower(carburant)                                   as carburant,
    {{ prix_decimal('prix') }}                         as prix,
    date_maj_prix,
    date_collecte,
    {{ jour_paris('date_collecte') }}                  as jour_collecte,
    date_maj_prix < {{ moins_jours('date_collecte', var('jours_peremption')) }}
                                                       as est_perime
from source
