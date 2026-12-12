-- Jour (date) d'un horodatage, en heure de Paris.
-- PostgreSQL : date_collecte est déjà l'heure de Paris, sans fuseau.
-- BigQuery : les TIMESTAMP sont des instants UTC, convertis en heure de Paris.
{% macro jour_paris(colonne) -%}
    {{ return(adapter.dispatch('jour_paris')(colonne)) }}
{%- endmacro %}

{% macro default__jour_paris(colonne) -%}
    cast({{ colonne }} as date)
{%- endmacro %}

{% macro bigquery__jour_paris(colonne) -%}
    date({{ colonne }}, 'Europe/Paris')
{%- endmacro %}
