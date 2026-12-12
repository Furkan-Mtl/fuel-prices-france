-- Prix médian national par jour de collecte et par carburant (historique
-- pour Looker Studio). Mêmes règles que fct_prix_actuels, appliquées à
-- chaque jour : dernière collecte du jour, prix périmés exclus.
with derniere_par_jour as (
    -- S'il y a eu plusieurs collectes le même jour, on garde la dernière
    select jour_collecte, max(date_collecte) as date_collecte
    from {{ ref('stg_prix') }}
    group by jour_collecte
)

select
    p.jour_collecte,
    p.carburant,
    round(cast({{ mediane('p.prix') }} as numeric), 3)  as prix_median,
    count(*)                                          as nb_prix
from {{ ref('stg_prix') }} p
join derniere_par_jour d on d.date_collecte = p.date_collecte
join {{ ref('stg_stations') }} s on s.id_station = p.id_station
where not p.est_perime
group by p.jour_collecte, p.carburant
