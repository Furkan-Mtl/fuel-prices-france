-- Échoue si, pour le dernier jour de collecte, la médiane de mart_prix_jour
-- diffère de la médiane nationale de mart_ecart_region (même collecte),
-- ou si un carburant n'est présent que d'un côté.
with dernier_jour as (
    select carburant, prix_median
    from {{ ref('mart_prix_jour') }}
    where jour_collecte = (select max(jour_collecte) from {{ ref('mart_prix_jour') }})
),

nationale as (
    select distinct carburant, prix_median_national
    from {{ ref('mart_ecart_region') }}
)

select
    coalesce(j.carburant, n.carburant) as carburant,
    j.prix_median,
    n.prix_median_national
from dernier_jour j
full outer join nationale n on n.carburant = j.carburant
where j.carburant is null
   or n.carburant is null
   or j.prix_median <> n.prix_median_national
