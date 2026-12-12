-- Échoue si mart_prix_jour a plusieurs lignes pour un même jour et carburant
select jour_collecte, carburant, count(*) as nb
from {{ ref('mart_prix_jour') }}
group by jour_collecte, carburant
having count(*) > 1
