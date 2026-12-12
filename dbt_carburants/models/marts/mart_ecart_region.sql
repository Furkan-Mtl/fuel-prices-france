-- Prix médian par région et par carburant, et écart à la médiane nationale
with nationale as (
    select
        carburant,
        {{ mediane('prix') }}                               as mediane_nationale
    from {{ ref('fct_prix_actuels') }}
    group by carburant
),

regionale as (
    select
        region,
        carburant,
        count(*)                                           as nb_stations,
        {{ mediane('prix') }}                               as mediane_region
    from {{ ref('fct_prix_actuels') }}
    where region is not null
    group by region, carburant
)

select
    r.region,
    r.carburant,
    r.nb_stations,
    round(cast(r.mediane_region as numeric), 3)                             as prix_median,
    round(cast(n.mediane_nationale as numeric), 3)                          as prix_median_national,
    {{ en_centimes('cast(r.mediane_region - n.mediane_nationale as numeric)') }} as ecart_centimes
from regionale r
join nationale n on n.carburant = r.carburant
