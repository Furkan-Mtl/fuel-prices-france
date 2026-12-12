-- Majuscule en début de mot. PostgreSQL coupe les mots sur tout caractère
-- non alphanumérique ; BigQuery seulement sur une liste, à laquelle on
-- ajoute l'apostrophe (« L'Isle-Adam » des deux côtés).
{% macro initcap_texte(expression) -%}
    {{ return(adapter.dispatch('initcap_texte')(expression)) }}
{%- endmacro %}

{% macro default__initcap_texte(expression) -%}
    initcap({{ expression }})
{%- endmacro %}

{% macro bigquery__initcap_texte(expression) -%}
    initcap({{ expression }}, " -'’()/.,;:_\"&+*!?[]")
{%- endmacro %}
