-- Heure d'un horodatage en heure de Paris, sans fuseau (DATETIME), pour
-- l'affichage. PostgreSQL : date_collecte est déjà l'heure de Paris, sans
-- fuseau. BigQuery : les TIMESTAMP sont des instants UTC, convertis.
{% macro heure_paris(colonne) -%}
    {{ return(adapter.dispatch('heure_paris')(colonne)) }}
{%- endmacro %}

{% macro default__heure_paris(colonne) -%}
    {{ colonne }}
{%- endmacro %}

{% macro bigquery__heure_paris(colonne) -%}
    datetime({{ colonne }}, 'Europe/Paris')
{%- endmacro %}
