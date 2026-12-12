-- Horodatage moins N jours d'horloge parisienne (juste au changement d'heure,
-- comme la vue v_prix_actuels de l'API).
{% macro moins_jours(colonne, jours) -%}
    {{ return(adapter.dispatch('moins_jours')(colonne, jours)) }}
{%- endmacro %}

{% macro default__moins_jours(colonne, jours) -%}
    {{ colonne }} - interval '{{ jours }} days'
{%- endmacro %}

{% macro bigquery__moins_jours(colonne, jours) -%}
    timestamp(datetime_sub(datetime({{ colonne }}, 'Europe/Paris'), interval {{ jours }} day), 'Europe/Paris')
{%- endmacro %}
